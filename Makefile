# AutoDoc Makefile

.PHONY: install install-dev install-npu test lint format typecheck clean serve index chat webui clone-fastapi clone-httpx index-fastapi setup download-model

# Installation
install:
	pip install -e .

install-dev:
	pip install -e ".[dev]"

install-npu:
	pip uninstall -y onnxruntime onnxruntime-genai
	pip install -e ".[dev,npu]"

# Testing
test:
	pytest -v

test-cov:
	pytest --cov=autodoc --cov-report=html

# Code quality
lint:
	ruff check .

format:
	ruff format .

typecheck:
	mypy autodoc

check: lint typecheck test

# Cleanup
clean:
	rm -rf __pycache__ .pytest_cache .coverage htmlcov dist build *.egg-info
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true

# Development
serve:
	autodoc serve

webui:
	@echo "Starting AutoDoc with Web UI..."
	@echo "Open http://localhost:8000/ui in your browser"
	autodoc serve

# Sample repo management
clone-fastapi:
	python -c "from autodoc.samples import clone_sample_repo; print(clone_sample_repo('fastapi'))"

clone-httpx:
	python -c "from autodoc.samples import clone_sample_repo; print(clone_sample_repo('httpx'))"

# Indexing
index-fastapi:
	autodoc index data/sample_repo/fastapi

# Chat
chat:
	autodoc chat

# Full setup
setup: install-dev clone-fastapi index-fastapi
	@echo "Setup complete! Run 'make webui' or 'make serve'"

# Model download helper
download-model:
	@echo "Download a quantized LLaMA-3B ONNX model from Hugging Face"
	@echo "Place files in models/llama-3b-onnx/"
	@echo "Required: model.onnx, tokenizer files, genai_config.json"