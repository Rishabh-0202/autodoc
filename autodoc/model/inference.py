"""ONNX model inference with NPU acceleration support."""

import asyncio
from collections.abc import AsyncGenerator, Iterator
from pathlib import Path
from typing import Optional

import onnxruntime as ort
import onnxruntime_genai as og
from loguru import logger

from autodoc.config import settings

# ONNX Runtime execution provider -> onnxruntime-genai provider name
_GENAI_PROVIDERS = {
    "dml": ("DmlExecutionProvider", "dml"),
    "vitisai": ("VitisAIExecutionProvider", "VitisAI"),
    "qnn": ("QNNExecutionProvider", "qnn"),
    "coreml": ("CoreMLExecutionProvider", "coreml"),
}

# Special tokens that should never be shown to the user.
_SPECIAL_TOKENS = ("<|eot_id|>", "<|end_of_text|>", "<|begin_of_text|>", "<|end|>", "<|endoftext|>")


def _pick(value, default):
    """Return `value` unless it is None (so 0 / 0.0 are respected)."""
    return default if value is None else value


class OnnxModel:
    """ONNX Runtime GenAI model for text generation."""

    def __init__(
        self,
        model_path: Optional[str] = None,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
        top_p: Optional[float] = None,
        use_npu: Optional[bool] = None,
        npu_provider: Optional[str] = None,
    ):
        self.model_path = Path(_pick(model_path, settings.model_path))
        self.max_tokens = _pick(max_tokens, settings.model_max_tokens)
        self.temperature = _pick(temperature, settings.model_temperature)
        self.top_p = _pick(top_p, settings.model_top_p)
        self.use_npu = _pick(use_npu, settings.use_npu)
        self.npu_provider = _pick(npu_provider, settings.npu_provider)

        self._model: Optional[og.Model] = None
        self._tokenizer: Optional[og.Tokenizer] = None

    @property
    def is_loaded(self) -> bool:
        return self._model is not None and self._tokenizer is not None

    def load(self) -> None:
        """Load the ONNX model and tokenizer."""
        if not self.model_path.exists():
            raise FileNotFoundError(f"Model directory not found: {self.model_path}")
        logger.info(f"Loading model from {self.model_path}")

        provider = self._resolve_provider() if self.use_npu else None
        if provider and hasattr(og, "Config"):
            # onnxruntime-genai >= 0.5: pick the execution provider explicitly.
            config = og.Config(str(self.model_path))
            config.clear_providers()
            config.append_provider(provider)
            self._model = og.Model(config)
        else:
            if provider:
                logger.warning(
                    "This onnxruntime-genai version cannot select providers from code; "
                    "set the provider in genai_config.json or upgrade onnxruntime-genai."
                )
            self._model = og.Model(str(self.model_path))
        self._tokenizer = og.Tokenizer(self._model)
        logger.info("Model loaded successfully")

    def _resolve_provider(self) -> Optional[str]:
        """Map the configured NPU provider to an onnxruntime-genai provider name."""
        available = ort.get_available_providers()
        wanted = self.npu_provider.lower()
        candidates = list(_GENAI_PROVIDERS) if wanted == "auto" else [wanted]
        for key in candidates:
            ort_name, genai_name = _GENAI_PROVIDERS.get(key, (None, None))
            if ort_name and ort_name in available:
                logger.info(f"Using execution provider: {genai_name}")
                return genai_name
        logger.warning(f"No NPU provider available for '{self.npu_provider}'; using CPU")
        return None

    def _iter_pieces(
        self,
        prompt: str,
        max_tokens: Optional[int],
        temperature: Optional[float],
        top_p: Optional[float],
    ) -> Iterator[str]:
        """Synchronously yield decoded text pieces as they are generated."""
        if not self.is_loaded:
            raise RuntimeError("Model not loaded. Call load() first.")

        max_new = _pick(max_tokens, self.max_tokens)
        temperature = _pick(temperature, self.temperature)
        top_p = _pick(top_p, self.top_p)

        input_ids = self._tokenizer.encode(prompt)
        params = og.GeneratorParams(self._model)
        # max_length counts prompt + generated tokens in onnxruntime-genai.
        options = {"max_length": len(input_ids) + max_new}
        if temperature > 0:
            options.update(do_sample=True, temperature=temperature, top_p=top_p)
        else:
            options.update(do_sample=False)
        params.set_search_options(**options)

        generator = og.Generator(self._model, params)
        generator.append_tokens(input_ids)
        stream = self._tokenizer.create_stream()  # handles multi-token characters/spaces

        while not generator.is_done():
            generator.generate_next_token()
            piece = stream.decode(generator.get_next_tokens()[0])
            if piece and piece not in _SPECIAL_TOKENS:
                yield piece

    def generate(
        self,
        prompt: str,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
        top_p: Optional[float] = None,
    ) -> str:
        """Generate text from prompt."""
        return "".join(self._iter_pieces(prompt, max_tokens, temperature, top_p)).strip()

    async def generate_stream(
        self,
        prompt: str,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
        top_p: Optional[float] = None,
    ) -> AsyncGenerator[str, None]:
        """Stream generated text; each step runs in a worker thread so the event loop stays free."""
        pieces = self._iter_pieces(prompt, max_tokens, temperature, top_p)
        sentinel = object()
        while True:
            piece = await asyncio.to_thread(next, pieces, sentinel)
            if piece is sentinel:
                break
            yield piece

    def count_tokens(self, text: str) -> int:
        """Count tokens in text."""
        if not self._tokenizer:
            raise RuntimeError("Tokenizer not loaded.")
        return len(self._tokenizer.encode(text))

    def unload(self) -> None:
        """Unload model and free resources."""
        self._model = None
        self._tokenizer = None
        logger.info("Model unloaded")
