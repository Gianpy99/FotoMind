"""Local multilingual vision-language embeddings via ONNX Runtime (ADR-0005).

Default model: ``onnx-community/siglip2-base-patch16-224-ONNX`` (768-dim, natively
multilingual including Italian and English). Models are downloaded lazily into
``cache_dir`` so the Docker image stays small and builds stay fast.
"""

import io
import logging
import threading
from pathlib import Path
from typing import Any, Protocol

import numpy as np

logger = logging.getLogger(__name__)

DEFAULT_MODEL_ID = "onnx-community/siglip2-base-patch16-224-ONNX"
DEFAULT_DIM = 768
_TEXT_FILE = "onnx/text_model_int8.onnx"
_VISION_FILE = "onnx/vision_model_int8.onnx"
_TOKENIZER_FILE = "tokenizer.json"
_IMAGE_SIZE = 224
_MAX_TEXT_LEN = 64


class EmbeddingProvider(Protocol):
    model_id: str
    dim: int

    def embed_text(self, text: str) -> list[float]: ...

    def embed_image(self, image_bytes: bytes) -> list[float]: ...


def _preferred_providers() -> list[str]:
    import onnxruntime as ort

    available = set(ort.get_available_providers())
    ordered = ["CUDAExecutionProvider", "DmlExecutionProvider", "CPUExecutionProvider"]
    chosen = [p for p in ordered if p in available]
    return chosen or list(available)


def _l2_normalise(arr: np.ndarray) -> list[float]:
    vec = np.asarray(arr, dtype=np.float32).reshape(-1)
    norm = float(np.linalg.norm(vec))
    if norm > 0:
        vec = vec / norm
    return vec.tolist()


def _pick_output(outputs: list[np.ndarray], names: list[str]) -> np.ndarray:
    for preferred in ("pooler_output", "text_embeds", "image_embeds"):
        if preferred in names:
            return outputs[names.index(preferred)]
    # Fallback: pick the first 2-D [1, dim] output if present, else last output.
    for out in outputs:
        if out.ndim == 2:
            return out
    return outputs[-1]


class Siglip2OnnxProvider:
    """Thread-safe lazy ONNX Runtime wrapper for SigLIP 2 text and vision encoders."""

    def __init__(
        self,
        cache_dir: Path,
        model_id: str = DEFAULT_MODEL_ID,
        dim: int = DEFAULT_DIM,
    ) -> None:
        self.cache_dir = Path(cache_dir)
        self.model_id = model_id
        self.dim = dim
        self._lock = threading.Lock()
        self._text_session: Any = None
        self._vision_session: Any = None
        self._tokenizer: Any = None

    def _download(self, filename: str) -> Path:
        from huggingface_hub import hf_hub_download

        target_dir = self.cache_dir / self.model_id.replace("/", "--")
        target_dir.mkdir(parents=True, exist_ok=True)
        path = hf_hub_download(
            repo_id=self.model_id,
            filename=filename,
            local_dir=str(target_dir),
        )
        return Path(path)

    def _ensure_text(self) -> tuple[Any, Any]:
        if self._text_session is not None and self._tokenizer is not None:
            return self._text_session, self._tokenizer
        with self._lock:
            if self._text_session is None or self._tokenizer is None:
                import onnxruntime as ort
                from tokenizers import Tokenizer

                tok_path = self._download(_TOKENIZER_FILE)
                model_path = self._download(_TEXT_FILE)
                tokenizer = Tokenizer.from_file(str(tok_path))
                # tokenizers 1.x returns a builder from from_file() that must be compiled.
                if hasattr(tokenizer, "compile"):
                    tokenizer = tokenizer.compile()
                session = ort.InferenceSession(str(model_path), providers=_preferred_providers())
                self._tokenizer = tokenizer
                self._text_session = session
                logger.info("ai.text_encoder.loaded", extra={"model": self.model_id})
        return self._text_session, self._tokenizer

    def _ensure_vision(self) -> Any:
        if self._vision_session is not None:
            return self._vision_session
        with self._lock:
            if self._vision_session is None:
                import onnxruntime as ort

                model_path = self._download(_VISION_FILE)
                providers = _preferred_providers()
                self._vision_session = ort.InferenceSession(str(model_path), providers=providers)
                logger.info(
                    "ai.vision_encoder.loaded",
                    extra={"model": self.model_id, "providers": providers},
                )
        return self._vision_session

    def embed_text(self, text: str) -> list[float]:
        session, tokenizer = self._ensure_text()
        # SigLIP 2 text encoder was trained on lowercased prompts padded/truncated to 64 tokens.
        encoded = tokenizer.encode(text.strip().lower())
        pad_id = tokenizer.token_to_id("<pad>")
        if pad_id is None:
            pad_id = 0
        ids = list(encoded.ids[:_MAX_TEXT_LEN])
        mask = list(encoded.attention_mask[:_MAX_TEXT_LEN])
        if len(ids) < _MAX_TEXT_LEN:
            pad_n = _MAX_TEXT_LEN - len(ids)
            ids.extend([pad_id] * pad_n)
            mask.extend([0] * pad_n)
        input_ids = np.asarray([ids], dtype=np.int64)
        inputs: dict[str, np.ndarray] = {"input_ids": input_ids}
        input_names = {i.name for i in session.get_inputs()}
        if "attention_mask" in input_names:
            inputs["attention_mask"] = np.asarray([mask], dtype=np.int64)
        out_names = [o.name for o in session.get_outputs()]
        outputs = session.run(out_names, inputs)
        return _l2_normalise(_pick_output(outputs, out_names))

    def embed_image(self, image_bytes: bytes) -> list[float]:
        from PIL import Image

        session = self._ensure_vision()
        with Image.open(io.BytesIO(image_bytes)) as img:
            rgb = img.convert("RGB").resize((_IMAGE_SIZE, _IMAGE_SIZE), Image.Resampling.BILINEAR)
            arr = np.asarray(rgb, dtype=np.float32) / 255.0
        # SigLIP normalises RGB channels with mean=0.5, std=0.5 -> [-1, 1], NCHW layout.
        arr = (arr - 0.5) / 0.5
        pixel_values = np.transpose(arr, (2, 0, 1))[None, ...]
        out_names = [o.name for o in session.get_outputs()]
        outputs = session.run(out_names, {"pixel_values": pixel_values})
        return _l2_normalise(_pick_output(outputs, out_names))
