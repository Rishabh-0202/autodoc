"""RAG pipeline for code documentation."""

import asyncio
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Optional

from autodoc.config import settings
from autodoc.embeddings.embedder import CodeEmbedder
from autodoc.model.inference import OnnxModel
from autodoc.parsing.chunker import CodeChunker
from autodoc.parsing.parser import CodeParser
from autodoc.vectorstore.store import VectorStore

SYSTEM_PROMPT = (
    "You are AutoDoc, an expert code documentation assistant. "
    "Answer questions about the codebase using the provided context. "
    "Be concise, accurate, and reference specific code when possible. "
    "If the context doesn't contain enough information, say so."
)


def format_chat_prompt(system: str, user: str, chat_format: Optional[str] = None) -> str:
    """Wrap system/user text in the chat template the model was trained with."""
    chat_format = (chat_format or settings.model_chat_format).lower()
    if chat_format == "phi3":
        return f"<|system|>\n{system}<|end|>\n<|user|>\n{user}<|end|>\n<|assistant|>\n"
    # LLaMA-3 instruct (default)
    return (
        "<|begin_of_text|>"
        f"<|start_header_id|>system<|end_header_id|>\n\n{system}<|eot_id|>"
        f"<|start_header_id|>user<|end_header_id|>\n\n{user}<|eot_id|>"
        "<|start_header_id|>assistant<|end_header_id|>\n\n"
    )


def _gen_kwargs(generation: Optional[dict]) -> dict:
    """Keep only the generation overrides that were actually set."""
    allowed = ("temperature", "top_p", "max_tokens")
    return {k: v for k, v in (generation or {}).items() if k in allowed and v is not None}


class RAGPipeline:
    """End-to-end RAG pipeline for code documentation."""

    def __init__(
        self,
        model: Optional[OnnxModel] = None,
        embedder: Optional[CodeEmbedder] = None,
        vector_store: Optional[VectorStore] = None,
        parser: Optional[CodeParser] = None,
        chunker: Optional[CodeChunker] = None,
    ):
        self.model = model or OnnxModel()
        self.embedder = embedder or CodeEmbedder()
        self.vector_store = vector_store or VectorStore()
        self.parser = parser or CodeParser()
        self.chunker = chunker or CodeChunker(parser=self.parser)

    def load_model(self) -> None:
        """Load the generation model (only needed for answering, not for indexing)."""
        self.model.load()

    def index_codebase(self, directory: Path, force_reindex: bool = False) -> int:
        """Index a codebase into the vector store."""
        # Absolute paths keep chunk IDs identical no matter how the folder was named.
        directory = Path(directory).expanduser().resolve()
        if force_reindex:
            self.vector_store.delete_collection()

        chunks = self.chunker.chunk_directory(directory)
        embeddings = self.embedder.embed_chunks(chunks) if chunks else None

        # Replace this directory's previous chunks so edited/deleted code doesn't linger.
        if not force_reindex:
            self.vector_store.delete_under(directory)
        if chunks:
            self.vector_store.add_chunks(chunks, embeddings)
        return len(chunks)

    def retrieve(
        self,
        question: str,
        top_k: Optional[int] = None,
        filter_dict: Optional[dict] = None,
    ) -> list[dict]:
        """Retrieve the chunks most relevant to a question."""
        query_embedding = self.embedder.embed_query(question)
        return self.vector_store.query(
            query_embedding, top_k=top_k or settings.rag_top_k, filter_dict=filter_dict
        )

    def query_with_sources(
        self,
        question: str,
        top_k: Optional[int] = None,
        filter_dict: Optional[dict] = None,
        generation: Optional[dict] = None,
    ) -> tuple[str, list[dict]]:
        """Answer a question and return the retrieved chunks used for it.

        `generation` may override temperature / top_p / max_tokens for this call.
        """
        results = self.retrieve(question, top_k, filter_dict)
        prompt = self._build_prompt(question, self._build_context(results))
        answer = self.model.generate(prompt, **_gen_kwargs(generation))
        return answer, results

    def query(
        self,
        question: str,
        top_k: Optional[int] = None,
        filter_dict: Optional[dict] = None,
    ) -> str:
        """Query the codebase with a question."""
        return self.query_with_sources(question, top_k, filter_dict)[0]

    async def query_stream(
        self,
        question: str,
        top_k: Optional[int] = None,
        filter_dict: Optional[dict] = None,
        generation: Optional[dict] = None,
    ) -> AsyncGenerator[str, None]:
        """Stream a query response token by token."""
        results = await asyncio.to_thread(self.retrieve, question, top_k, filter_dict)
        prompt = self._build_prompt(question, self._build_context(results))
        async for token in self.model.generate_stream(prompt, **_gen_kwargs(generation)):
            yield token

    def _build_context(self, results: list[dict]) -> str:
        """Build context string from retrieval results."""
        if not results:
            return "No relevant code found."

        limit = settings.rag_max_snippet_chars
        context_parts = ["Here are relevant code snippets from the codebase:\n"]
        for i, result in enumerate(results, 1):
            meta = result["metadata"]
            code = result["content"]
            if len(code) > limit:
                code = code[:limit] + "\n... [truncated]"
            context_parts.append(
                f"--- Result {i} (distance: {result['distance']:.3f}) ---\n"
                f"File: {meta.get('file_path', 'unknown')}\n"
                f"Type: {meta.get('chunk_type', 'unknown')}\n"
                f"Name: {meta.get('name', 'unknown')}\n"
                f"Content:\n{code}\n"
            )
        return "\n".join(context_parts)

    def _build_prompt(self, question: str, context: str) -> str:
        """Build the generation prompt."""
        return format_chat_prompt(SYSTEM_PROMPT, f"Context:\n{context}\n\nQuestion: {question}")

    def get_stats(self) -> dict:
        """Get pipeline statistics."""
        return {
            "indexed_chunks": self.vector_store.count(),
            "embedding_dimension": self.embedder.get_dimension(),
            "model_loaded": self.model.is_loaded,
        }
