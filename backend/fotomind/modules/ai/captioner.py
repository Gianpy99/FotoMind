"""Vision-LLM auto-captioning provider (ADR-0005: local-first via Ollama or OpenAI-compat API).

Only derived 512 px thumbnails are ever sent; originals and file paths never leave the PC.
"""

import base64
from typing import Protocol

import httpx

DEFAULT_CAPTION_API_URL = "http://127.0.0.1:11434/v1"
DEFAULT_CAPTION_MODEL = "qwen2.5vl:3b"

_CAPTION_PROMPT = (
    "Output ONLY three short lines with no preamble or markdown:\n"
    "EN: 1-2 factual sentences describing the photo.\n"
    "IT: Accurate, natural Italian translation of EN (use standard everyday Italian).\n"
    "Objects: short comma-separated list of clearly visible physical objects in English and "
    "Italian. Only list items you can clearly see in the image; never invent or assume anything."
)


class CaptionProvider(Protocol):
    model_id: str

    def caption_image(self, image_bytes: bytes) -> str: ...


class OpenAICompatVisionCaptioner:
    """Calls any OpenAI-compatible Vision chat endpoint (local Ollama, OpenAI, Gemini, etc.)."""

    def __init__(
        self,
        api_url: str = DEFAULT_CAPTION_API_URL,
        model_id: str = DEFAULT_CAPTION_MODEL,
        api_key: str | None = None,
        timeout_s: float = 120.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.api_url = api_url.rstrip("/")
        self.model_id = model_id
        self.api_key = api_key
        self.timeout_s = timeout_s
        self._client = client

    def caption_image(self, image_bytes: bytes) -> str:
        b64 = base64.b64encode(image_bytes).decode("ascii")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload = {
            "model": self.model_id,
            "temperature": 0.0,
            "max_tokens": 260,
            "reasoning_effort": "none",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": _CAPTION_PROMPT},
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
                        },
                    ],
                }
            ],
        }
        if self._client is not None:
            resp = self._client.post(
                f"{self.api_url}/chat/completions",
                json=payload,
                headers=headers,
                timeout=self.timeout_s,
            )
        else:
            with httpx.Client(timeout=self.timeout_s) as owned:
                resp = owned.post(
                    f"{self.api_url}/chat/completions",
                    json=payload,
                    headers=headers,
                )
        resp.raise_for_status()
        text = str(resp.json()["choices"][0]["message"]["content"]).strip()
        return " ".join(text.split())[:1000]
