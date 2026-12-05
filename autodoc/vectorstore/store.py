"""Vector store using ChromaDB."""

from pathlib import Path
from typing import Optional

import chromadb
from chromadb.config import Settings as ChromaSettings
import numpy as np
from loguru import logger

from autodoc.config import settings
from autodoc.parsing.chunker import Chunk

_MAX_BATCH = 4000  # stay under Chroma's max batch size


class VectorStore:
    """ChromaDB-backed vector store for code chunks."""

    def __init__(
        self,
        persist_dir: Optional[str] = None,
        collection_name: Optional[str] = None,
    ):
        self.persist_dir = Path(persist_dir or settings.chroma_persist_dir)
        self.collection_name = collection_name or settings.chroma_collection
        self._client: Optional[chromadb.PersistentClient] = None
        self._collection = None

    @property
    def client(self) -> chromadb.PersistentClient:
        """Lazy-initialize ChromaDB client."""
        if self._client is None:
            self.persist_dir.mkdir(parents=True, exist_ok=True)
            self._client = chromadb.PersistentClient(
                path=str(self.persist_dir),
                settings=ChromaSettings(anonymized_telemetry=False),
            )
        return self._client

    @property
    def collection(self):
        """Get or create the collection."""
        if self._collection is None:
            self._collection = self.client.get_or_create_collection(
                name=self.collection_name,
                metadata={"hnsw:space": "cosine", "embedding_model": settings.embedding_model},
            )
            stored = (self._collection.metadata or {}).get("embedding_model")
            if stored and stored != settings.embedding_model:
                raise RuntimeError(
                    f"Collection '{self.collection_name}' was built with embedding model "
                    f"'{stored}', but EMBEDDING_MODEL is '{settings.embedding_model}'. "
                    "Re-index with --force (or force_reindex=true) to rebuild it."
                )
        return self._collection

    def add_chunks(self, chunks: list[Chunk], embeddings: np.ndarray) -> None:
        """Add (or update) chunks with their embeddings. Re-indexing is idempotent."""
        # De-duplicate ids defensively; the last occurrence wins.
        by_id = {chunk.id: i for i, chunk in enumerate(chunks)}
        order = sorted(by_id.values())
        for start in range(0, len(order), _MAX_BATCH):
            idx = order[start:start + _MAX_BATCH]
            self.collection.upsert(
                ids=[chunks[i].id for i in idx],
                documents=[chunks[i].content for i in idx],
                embeddings=embeddings[idx].tolist(),
                metadatas=[self._chunk_to_metadata(chunks[i]) for i in idx],
            )

    def query(
        self,
        query_embedding: np.ndarray,
        top_k: Optional[int] = None,
        filter_dict: Optional[dict] = None,
    ) -> list[dict]:
        """Query the vector store."""
        top_k = top_k or settings.rag_top_k
        total = self.collection.count()
        if total == 0:
            return []
        results = self.collection.query(
            query_embeddings=[query_embedding.tolist()],
            n_results=min(top_k, total),
            where=self._build_where(filter_dict),
            include=["documents", "metadatas", "distances"],
        )
        return self._format_results(results)

    @staticmethod
    def _build_where(filter_dict: Optional[dict]) -> Optional[dict]:
        """Turn a flat {field: value} dict into a valid Chroma `where` clause."""
        if not filter_dict:
            return None
        if any(k.startswith("$") for k in filter_dict):
            return filter_dict  # already an operator expression
        conditions = [{k: v} for k, v in filter_dict.items() if v is not None]
        if not conditions:
            return None
        return conditions[0] if len(conditions) == 1 else {"$and": conditions}

    @staticmethod
    def _sanitize(value):
        """Chroma metadata values must be str/int/float/bool."""
        if isinstance(value, (list, tuple, set)):
            return ", ".join(str(v) for v in value)
        if isinstance(value, (str, int, float, bool)):
            return value
        return str(value)

    def _format_results(self, results: dict) -> list[dict]:
        """Format ChromaDB results."""
        if not results["ids"] or not results["ids"][0]:
            return []

        formatted = []
        for i in range(len(results["ids"][0])):
            formatted.append({
                "id": results["ids"][0][i],
                "content": results["documents"][0][i],
                "metadata": results["metadatas"][0][i],
                "distance": results["distances"][0][i],
            })
        return formatted

    def _chunk_to_metadata(self, chunk: Chunk) -> dict:
        """Convert chunk to ChromaDB metadata."""
        metadata = {
            "file_path": str(chunk.file_path),
            "language": chunk.language,
            "chunk_type": chunk.chunk_type,
            "name": chunk.name,
            "start_line": chunk.start_line,
            "end_line": chunk.end_line,
        }
        if chunk.signature:
            metadata["signature"] = chunk.signature
        if chunk.docstring:
            metadata["docstring"] = chunk.docstring[:500]  # Truncate long docstrings
        metadata.update(chunk.metadata)
        return {k: self._sanitize(v) for k, v in metadata.items() if v is not None}

    def delete_under(self, directory: Path) -> int:
        """Delete every chunk whose file lives inside `directory` (used before re-indexing it)."""
        root = Path(directory).resolve()
        stale: list[str] = []
        offset = 0
        while True:
            page = self.collection.get(include=["metadatas"], limit=_MAX_BATCH, offset=offset)
            ids = page["ids"]
            if not ids:
                break
            for chunk_id, meta in zip(ids, page["metadatas"]):
                path = Path((meta or {}).get("file_path", ""))
                if path == root or root in path.parents:
                    stale.append(chunk_id)
            offset += len(ids)
        for start in range(0, len(stale), _MAX_BATCH):
            self.collection.delete(ids=stale[start:start + _MAX_BATCH])
        return len(stale)

    def delete_collection(self) -> None:
        """Delete the collection (for re-indexing)."""
        try:
            self.client.delete_collection(self.collection_name)
            self._collection = None
        except Exception as e:  # collection may not exist yet
            logger.debug(f"delete_collection: {e}")
            self._collection = None

    def count(self) -> int:
        """Get number of documents in collection."""
        return self.collection.count()