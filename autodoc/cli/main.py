"""CLI for AutoDoc."""

from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.prompt import Prompt

from autodoc.config import settings
from autodoc.rag.pipeline import RAGPipeline

app = typer.Typer(name="autodoc", help="AutoDoc - Generative AI Documentation Assistant")
console = Console()


def _load_pipeline() -> RAGPipeline:
    """Create a pipeline with the generation model loaded, or exit with a clear message."""
    pipeline = RAGPipeline()
    try:
        pipeline.load_model()
    except Exception as e:
        console.print(f"[red]Could not load model from '{settings.model_path}': {e}[/red]")
        raise typer.Exit(1) from e
    return pipeline


@app.command()
def index(
    directory: Path = typer.Argument(..., help="Path to codebase directory"),
    force: bool = typer.Option(False, "--force", "-f", help="Force re-indexing"),
):
    """Index a codebase for querying."""
    if not directory.exists():
        console.print(f"[red]Directory not found: {directory}[/red]")
        raise typer.Exit(1)

    console.print(f"[blue]Indexing {directory}...[/blue]")
    pipeline = RAGPipeline()  # indexing only needs the embedder and vector store
    count = pipeline.index_codebase(directory, force_reindex=force)
    console.print(f"[green]Indexed {count} chunks[/green]")


@app.command()
def query(
    question: str = typer.Argument(..., help="Question about the codebase"),
    top_k: int = typer.Option(settings.rag_top_k, "--top-k", "-k", min=1, max=50, help="Number of chunks to retrieve"),
    language: Optional[str] = typer.Option(None, "--lang", "-l", help="Filter by language"),
    chunk_type: Optional[str] = typer.Option(None, "--type", "-t", help="Filter by chunk type"),
):
    """Query the indexed codebase."""
    pipeline = _load_pipeline()

    filter_dict = {}
    if language:
        filter_dict["language"] = language
    if chunk_type:
        filter_dict["chunk_type"] = chunk_type

    with console.status("[bold green]Thinking...[/bold green]"):
        answer = pipeline.query(question, top_k=top_k, filter_dict=filter_dict or None)

    console.print(Panel(Markdown(answer), title="Answer", border_style="green"))


@app.command()
def chat(
    top_k: int = typer.Option(settings.rag_top_k, "--top-k", "-k", min=1, max=50, help="Number of chunks to retrieve"),
    language: Optional[str] = typer.Option(None, "--lang", "-l", help="Filter by language"),
    chunk_type: Optional[str] = typer.Option(None, "--type", "-t", help="Filter by chunk type"),
):
    """Interactive chat mode."""
    pipeline = _load_pipeline()

    filter_dict = {}
    if language:
        filter_dict["language"] = language
    if chunk_type:
        filter_dict["chunk_type"] = chunk_type

    console.print(Panel("[bold]AutoDoc Chat Mode[/bold]\nType 'exit' or 'quit' to leave", border_style="blue"))

    while True:
        question = Prompt.ask("\n[bold cyan]You[/bold cyan]")
        if question.lower() in ("exit", "quit"):
            break

        with console.status("[bold green]Thinking...[/bold green]"):
            answer = pipeline.query(question, top_k=top_k, filter_dict=filter_dict or None)

        console.print(Panel(Markdown(answer), title="AutoDoc", border_style="green"))


@app.command()
def stats():
    """Show pipeline statistics."""
    pipeline = RAGPipeline()
    stats = pipeline.get_stats()

    console.print(Panel(
        f"Indexed chunks: {stats['indexed_chunks']}\n"
        f"Embedding dimension: {stats['embedding_dimension']}\n"
        f"Model loaded: {stats['model_loaded']} (stats does not load the model)",
        title="AutoDoc Stats",
        border_style="blue",
    ))


@app.command()
def serve(
    host: str = typer.Option(settings.api_host, "--host", help="Host to bind"),
    port: int = typer.Option(settings.api_port, "--port", "-p", help="Port to bind"),
    reload: bool = typer.Option(settings.api_reload, "--reload", help="Enable auto-reload"),
):
    """Start the API server."""
    import uvicorn
    uvicorn.run(
        "autodoc.api.main:app",
        host=host,
        port=port,
        reload=reload,
    )


if __name__ == "__main__":
    app()