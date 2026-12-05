"""Web UI routes for AutoDoc."""

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from pathlib import Path

router = APIRouter()

# Templates directory
templates_dir = Path(__file__).parent / "templates"
templates = Jinja2Templates(directory=str(templates_dir))


@router.get("/ui", response_class=HTMLResponse)
async def web_ui(request: Request):
    """Serve the Web UI."""
    return templates.TemplateResponse(request, "index.html")


@router.get("/ui/", response_class=HTMLResponse)
async def web_ui_slash(request: Request):
    """Serve the Web UI (with trailing slash)."""
    return templates.TemplateResponse(request, "index.html")