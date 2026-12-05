"""Sample repository management."""

import subprocess
from pathlib import Path
from typing import Optional

from autodoc.config import settings


SAMPLE_REPOS = {
    "fastapi": "https://github.com/fastapi/fastapi.git",
    "httpx": "https://github.com/encode/httpx.git",
    "pydantic": "https://github.com/pydantic/pydantic.git",
    "rich": "https://github.com/Textualize/rich.git",
    "typer": "https://github.com/fastapi/typer.git",
}


def clone_sample_repo(name: str, target_dir: Optional[Path] = None) -> Path:
    """Clone a sample repository."""
    if name not in SAMPLE_REPOS:
        raise ValueError(f"Unknown sample repo: {name}. Available: {list(SAMPLE_REPOS.keys())}")

    base = settings.sample_repo_dir.resolve()
    target_dir = (target_dir or base / name).resolve()
    if target_dir != base and base not in target_dir.parents:
        raise ValueError(f"target_dir must be inside {base}")
    target_dir.parent.mkdir(parents=True, exist_ok=True)

    if target_dir.exists():
        # Update existing repo
        subprocess.run(["git", "-C", str(target_dir), "pull"], check=True, capture_output=True)
    else:
        # Clone new repo
        subprocess.run(["git", "clone", "--depth", "1", SAMPLE_REPOS[name], str(target_dir)], check=True, capture_output=True)

    return target_dir


def list_sample_repos() -> list[str]:
    """List available sample repositories."""
    return list(SAMPLE_REPOS.keys())