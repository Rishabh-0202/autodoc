"""Configuration management for AutoDoc."""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # API (bind to localhost by default; set API_HOST=0.0.0.0 to expose it deliberately)
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    api_reload: bool = False
    cors_origins: list[str] = ["http://localhost:8000", "http://127.0.0.1:8000"]
    # If non-empty, /index only accepts directories inside one of these roots.
    allowed_index_roots: list[str] = []

    # Model
    model_path: str = "models/llama-3b-onnx"
    model_max_tokens: int = 1024  # max *new* tokens per answer
    model_temperature: float = 0.3
    model_top_p: float = 0.9
    model_chat_format: str = "llama3"  # llama3, phi3

    # Embeddings
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_device: str = "cpu"

    # Vector Store
    chroma_persist_dir: str = "data/chroma"
    chroma_collection: str = "autodoc_code"

    # RAG
    rag_top_k: int = 5
    rag_chunk_size: int = 512
    rag_chunk_overlap: int = 50
    rag_max_snippet_chars: int = 3000

    # Code Parsing
    parser_languages: list[str] = ["python", "javascript", "typescript", "rust", "go"]
    parser_max_file_bytes: int = 1_000_000  # skip larger (usually generated/minified) files

    # Paths
    data_dir: Path = Path("data")
    sample_repo_dir: Path = Path("data/sample_repo")

    # NPU/Acceleration
    use_npu: bool = False
    npu_provider: str = "auto"  # auto, dml, vitisai, qnn, coreml


settings = Settings()
