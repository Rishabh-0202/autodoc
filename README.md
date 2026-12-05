# AutoDoc - Generative AI Documentation Assistant

AutoDoc is a Cursor-like code documentation assistant that uses a quantized LLaMA-3B model with ONNX Runtime GenAI for efficient inference, combined with a RAG pipeline for context-aware code understanding.

## Features

- **ONNX Acceleration**: Runs quantized LLaMA-3B on CPU by default, or on a GPU/NPU via DirectML, QNN, VitisAI or CoreML
- **RAG Pipeline**: Retrieval-Augmented Generation with ChromaDB vector store
- **AST-based Code Parsing**: Tree-sitter powered parsing for Python, JavaScript, TypeScript, Rust, Go
- **Smart Chunking**: Function, class, method, and module-level chunks with metadata
- **FastAPI + CLI**: REST API and interactive chat interface
- **Streaming Responses**: Token-by-token generation for better UX

## Architecture

```
┌─────────────────┐     ┌──────────────────┐     ┌─────────────────┐
│  Code Parser    │────▶│  Code Chunker    │────▶│  Embeddings     │
│  (tree-sitter)  │     │  (AST-aware)     │     │  (MiniLM-L6)    │
└─────────────────┘     └──────────────────┘     └────────┬────────┘
                                                          │
                    ┌──────────────────┐     ┌────────────▼────────┐
                    │  Vector Store    │◀────│  ChromaDB         │
                    │  (ChromaDB)      │     └───────────────────┘
                    └────────┬─────────┘
                             │
                    ┌────────▼────────┐     ┌──────────────────┐
                    │  RAG Pipeline   │────▶│  LLaMA-3B ONNX   │
                    │  (Retrieve+Gen) │     │  (ONNX Runtime)  │
                    └─────────────────┘     └──────────────────┘
```

## Quick Start

### Installation

```bash
# Clone and install
git clone <this-repo>
cd autodoc
pip install -e ".[dev]"

# For GPU/NPU acceleration see "NPU / GPU Acceleration" below
```

### Download Model

Download a quantized LLaMA-3B ONNX model (e.g., from Hugging Face):

```bash
mkdir -p models/llama-3b-onnx
# Place model.onnx, tokenizer files, genai_config.json in models/llama-3b-onnx/
```

### Index a Codebase

```bash
# Using a sample repo
autodoc index data/sample_repo/fastapi

# Or your own codebase
autodoc index /path/to/your/project
```

### Query the Codebase

```bash
# Single query
autodoc query "How does the routing system work?"

# Interactive chat
autodoc chat
```

### Start API Server

```bash
autodoc serve
# API available at http://localhost:8000
# Docs at http://localhost:8000/docs
# Web UI at http://localhost:8000/ui
```

## Web UI

AutoDoc includes a built-in web interface for interactive codebase querying:

```bash
autodoc serve
# Open http://localhost:8000/ui in your browser
```

### Features

- **Chat Interface** - Ask questions about your codebase with streaming responses
- **Source Citations** - View retrieved code chunks with file paths, types, and full source
- **Filtering** - Filter results by language (Python, JS, TS, Rust, Go) and chunk type
- **Index Management** - Index new codebases or sample repositories (FastAPI, HTTPX, Pydantic, Rich)
- **Settings Panel** - Configure model parameters, RAG settings, and NPU acceleration
- **Real-time Stats** - Monitor indexed chunks, embedding dimensions, and model status
- **Responsive Design** - Works on desktop and mobile

### Screenshots

The Web UI provides a clean, dark-themed interface with:
- Collapsible sidebar navigation
- Streaming token-by-token responses
- Expandable source code cards with syntax highlighting
- Toast notifications for actions
- Keyboard shortcuts (Enter to send, Shift+Enter for new line)

## API Usage

```python
import httpx

# Index
httpx.post("http://localhost:8000/index", json={"directory": "/path/to/code"})

# Query
response = httpx.post("http://localhost:8000/query", json={
    "question": "How do I authenticate users?",
    "top_k": 5,
    "filter_language": "python",
})
print(response.json()["answer"])
```

## Configuration

Environment variables (or `.env` file):

```env
# API
API_HOST=127.0.0.1   # use 0.0.0.0 only if you want to expose the server
API_PORT=8000

# Model
MODEL_PATH=models/llama-3b-onnx
MODEL_MAX_TOKENS=1024   # max new tokens per answer
MODEL_CHAT_FORMAT=llama3   # llama3 or phi3
MODEL_TEMPERATURE=0.3
MODEL_TOP_P=0.9

# Embeddings
EMBEDDING_MODEL=sentence-transformers/all-MiniLM-L6-v2
EMBEDDING_DEVICE=cpu

# Vector Store
CHROMA_PERSIST_DIR=data/chroma
CHROMA_COLLECTION=autodoc_code

# RAG
RAG_TOP_K=5
RAG_CHUNK_SIZE=512
RAG_CHUNK_OVERLAP=50

# NPU
USE_NPU=false
NPU_PROVIDER=auto  # auto, dml, vitisai, qnn, coreml
```

## NPU / GPU Acceleration

By default AutoDoc runs the model on the CPU, which works on any machine.

| Platform | Provider | Setup |
|----------|----------|-------|
| Any Windows PC with a DirectX 12 GPU or NPU (Intel, AMD, NVIDIA) | DirectML (`dml`) | see below |
| Qualcomm Snapdragon X | QNN (`qnn`) | Qualcomm's ONNX Runtime GenAI build |
| AMD Ryzen AI (XDNA) | VitisAI (`vitisai`) | AMD Ryzen AI Software SDK |
| Apple Silicon | CoreML (`coreml`) | onnxruntime build with CoreML |

DirectML on Windows (the DirectML packages replace the CPU ones, so remove those first):

```powershell
pip uninstall -y onnxruntime onnxruntime-genai
pip install -e ".[npu]"
```

Use a model exported for DirectML (e.g. a `*-directml-int4` ONNX build), then enable it:

```env
USE_NPU=true
NPU_PROVIDER=dml   # or auto
```

## Project Structure

```
autodoc/
├── autodoc/
│   ├── api/           # FastAPI server
│   ├── cli/           # CLI commands
│   ├── config.py      # Configuration
│   ├── embeddings/    # Embedding generation
│   ├── model/         # ONNX model inference
│   ├── parsing/       # Code parsing & chunking
│   ├── rag/           # RAG pipeline
│   ├── vectorstore/   # ChromaDB wrapper
│   └── samples.py     # Sample repo management
├── data/              # Data directory (gitignored)
├── models/            # Model directory (gitignored)
├── tests/             # Tests
└── pyproject.toml
```

## Development

```bash
# Run tests
pytest

# Lint
ruff check .
ruff format .

# Type check
mypy autodoc
```

## License

MIT