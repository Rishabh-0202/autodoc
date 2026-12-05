"""FastAPI application for AutoDoc."""

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.concurrency import run_in_threadpool
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from loguru import logger

from autodoc.config import settings
from autodoc.rag.pipeline import RAGPipeline
from autodoc.api.webui import router as webui_router
from autodoc.samples import clone_sample_repo, list_sample_repos


# Global pipeline instance
pipeline: Optional[RAGPipeline] = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan manager."""
    global pipeline
    logger.info("Starting AutoDoc API...")
    pipeline = RAGPipeline()
    try:
        await run_in_threadpool(pipeline.load_model)
    except Exception as e:  # indexing and retrieval still work without the LLM
        logger.error(f"Model failed to load ({e}); answering is disabled until it is fixed")
    logger.info("AutoDoc API ready")
    yield
    logger.info("Shutting down AutoDoc API...")


app = FastAPI(
    title="AutoDoc API",
    description="Generative AI Documentation Assistant with RAG",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include Web UI router
app.include_router(webui_router)

# Serve static files (if any)
static_dir = Path(__file__).parent / "static"
if static_dir.exists():
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")


class QueryRequest(BaseModel):
    """Query request model."""
    question: str = Field(..., min_length=1, max_length=4000, description="Question about the codebase")
    top_k: Optional[int] = Field(None, ge=1, le=50, description="Number of chunks to retrieve")
    filter_language: Optional[str] = Field(None, description="Filter by language")
    filter_type: Optional[str] = Field(None, description="Filter by chunk type (function, class, etc.)")
    filter_dict: Optional[dict] = Field(None, description="Flat metadata filter, e.g. {'language': 'python'}")
    stream: bool = Field(False, description="Stream response")
    temperature: Optional[float] = Field(None, ge=0.0, le=2.0, description="Sampling temperature")
    top_p: Optional[float] = Field(None, gt=0.0, le=1.0, description="Nucleus sampling top-p")
    max_tokens: Optional[int] = Field(None, ge=1, le=8192, description="Max new tokens")

    def generation(self) -> dict:
        """Per-request generation overrides (None means use server defaults)."""
        return {"temperature": self.temperature, "top_p": self.top_p, "max_tokens": self.max_tokens}

    def filters(self) -> Optional[dict]:
        """Merge the explicit filter fields and `filter_dict` into one flat dict."""
        merged = dict(self.filter_dict or {})
        if self.filter_language:
            merged["language"] = self.filter_language
        if self.filter_type:
            merged["chunk_type"] = self.filter_type
        if isinstance(merged.get("file_path"), str):
            # Stored paths are absolute and resolved (e.g. drive letter casing on Windows).
            merged["file_path"] = str(Path(merged["file_path"]).expanduser().resolve())
        return merged or None


class IndexRequest(BaseModel):
    """Index request model."""
    directory: str = Field(..., description="Path to codebase directory")
    force_reindex: bool = Field(False, description="Force re-indexing")


class QueryResponse(BaseModel):
    """Query response model."""
    answer: str
    sources: list[dict]


class RetrieveResponse(BaseModel):
    """Retrieval-only response model."""
    sources: list[dict]


def _require_pipeline() -> RAGPipeline:
    if not pipeline:
        raise HTTPException(status_code=503, detail="Pipeline not initialized")
    return pipeline


def _require_model() -> RAGPipeline:
    p = _require_pipeline()
    if not p.model.is_loaded:
        raise HTTPException(status_code=503, detail="Model not loaded; check MODEL_PATH and the server log")
    return p


def _check_index_dir(directory: Path) -> Path:
    """Resolve and validate a directory to index."""
    directory = directory.expanduser().resolve()
    if not directory.is_dir():
        raise HTTPException(status_code=400, detail=f"Directory not found: {directory}")
    roots = [Path(r).expanduser().resolve() for r in settings.allowed_index_roots]
    if roots and not any(directory == r or r in directory.parents for r in roots):
        raise HTTPException(status_code=403, detail="Directory is outside the allowed index roots")
    return directory


class StatsResponse(BaseModel):
    """Stats response model."""
    indexed_chunks: int
    embedding_dimension: int
    model_loaded: bool


@app.get("/health")
async def health():
    """Health check endpoint."""
    return {"status": "healthy"}


@app.get("/config")
async def config():
    """Server-side defaults the web UI shows (read-only; they come from .env)."""
    return {
        "model_path": settings.model_path,
        "model_max_tokens": settings.model_max_tokens,
        "model_temperature": settings.model_temperature,
        "model_top_p": settings.model_top_p,
        "model_chat_format": settings.model_chat_format,
        "rag_top_k": settings.rag_top_k,
        "rag_chunk_size": settings.rag_chunk_size,
        "rag_chunk_overlap": settings.rag_chunk_overlap,
        "use_npu": settings.use_npu,
        "npu_provider": settings.npu_provider,
    }


@app.get("/stats", response_model=StatsResponse)
async def stats():
    """Get pipeline statistics."""
    return await run_in_threadpool(_require_pipeline().get_stats)


@app.post("/index")
async def index_codebase(request: IndexRequest):
    """Index a codebase."""
    p = _require_pipeline()
    directory = _check_index_dir(Path(request.directory))
    count = await run_in_threadpool(p.index_codebase, directory, request.force_reindex)
    return {"indexed_chunks": count, "directory": str(directory)}


@app.post("/retrieve", response_model=RetrieveResponse)
async def retrieve(request: QueryRequest):
    """Return the chunks relevant to a question without generating an answer."""
    p = _require_pipeline()
    results = await run_in_threadpool(p.retrieve, request.question, request.top_k, request.filters())
    return RetrieveResponse(sources=results)


@app.post("/query", response_model=QueryResponse)
async def query_codebase(request: QueryRequest):
    """Query the codebase."""
    p = _require_model()

    if request.stream:
        return StreamingResponse(
            stream_query(request.question, request.top_k, request.filters(), request.generation()),
            media_type="text/plain",
        )

    answer, results = await run_in_threadpool(
        p.query_with_sources, request.question, request.top_k, request.filters(), request.generation()
    )
    return QueryResponse(answer=answer, sources=results)


async def stream_query(
    question: str, top_k: Optional[int], filter_dict: Optional[dict], generation: Optional[dict] = None
):
    """Stream query response."""
    if not pipeline or not pipeline.model.is_loaded:
        yield "Error: model not loaded\n"
        return

    try:
        async for token in pipeline.query_stream(
            question, top_k=top_k, filter_dict=filter_dict, generation=generation
        ):
            yield token
    except Exception as e:
        logger.exception("Streaming query failed")
        yield f"\n[Error: {e}]"


# Sample Repository Endpoints
class CloneRequest(BaseModel):
    """Clone request model."""
    name: str = Field(..., description="Sample repository name")
    target_dir: Optional[str] = Field(None, description="Target directory inside the sample repo dir (optional)")


@app.get("/samples")
async def list_samples():
    """List available sample repositories."""
    return {"repositories": list_sample_repos()}


@app.post("/samples/clone")
async def clone_sample(request: CloneRequest):
    """Clone a sample repository."""
    try:
        target = Path(request.target_dir) if request.target_dir else None
        path = await run_in_threadpool(clone_sample_repo, request.name, target)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        logger.exception("Clone failed")
        raise HTTPException(status_code=500, detail=f"Clone failed: {e}") from e
    return {"path": str(path), "name": request.name}
