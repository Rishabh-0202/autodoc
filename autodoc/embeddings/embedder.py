"""Code embeddings using sentence-transformers."""

from pathlib import Path
from typing import Optional

import numpy as np
from sentence_transformers import SentenceTransformer

from autodoc.config import settings
from autodoc.parsing.chunker import Chunk


class CodeEmbedder:
    """Generate embeddings for code chunks."""

    def __init__(
        self,
        model_name: str = None,
        device: str = None,
        batch_size: int = 32,
    ):
        self.model_name = model_name or settings.embedding_model
        self.device = device or settings.embedding_device
        self.batch_size = batch_size
        self._model: Optional[SentenceTransformer] = None

    @property
    def model(self) -> SentenceTransformer:
        """Lazy-load the embedding model."""
        if self._model is None:
            self._model = SentenceTransformer(self.model_name, device=self.device)
        return self._model

    def embed_chunks(self, chunks: list[Chunk]) -> np.ndarray:
        """Generate embeddings for a list of chunks."""
        texts = [self._chunk_to_text(chunk) for chunk in chunks]
        embeddings = self.model.encode(
            texts,
            batch_size=self.batch_size,
            show_progress_bar=True,
            convert_to_numpy=True,
            normalize_embeddings=True,
        )
        return embeddings

    def embed_query(self, query: str) -> np.ndarray:
        """Generate embedding for a query."""
        return self.model.encode(
            query,
            convert_to_numpy=True,
            normalize_embeddings=True,
        )

    def _chunk_to_text(self, chunk: Chunk) -> str:
        """Convert chunk to text for embedding."""
        parts = []

        if chunk.docstring:
            parts.append(f"Documentation: {chunk.docstring}")

        parts.append(f"Code ({chunk.chunk_type} '{chunk.name}'):")
        parts.append(chunk.content)

        if chunk.metadata.get("imports"):
            parts.append(f"Imports: {', '.join(chunk.metadata['imports'])}")

        return "\n\n".join(parts)

    def get_dimension(self) -> int:
        """Get embedding dimension."""
        model = self.model
        # sentence-transformers >= 6 renamed this method; keep older versions working.
        getter = getattr(model, "get_embedding_dimension", None) or model.get_sentence_embedding_dimension
        return getter()