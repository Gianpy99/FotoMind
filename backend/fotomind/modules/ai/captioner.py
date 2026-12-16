"""Vision-LLM auto-captioning provider (ADR-0005: local-first via Ollama or OpenAI-compat API).

Only derived 512 px thumbnails are ever sent; originals and file paths never leave the PC.
"""

import base64
from typing import Protocol

import httpx

DEFAULT_CAPTION_API_URL = "http://127.0.0.1:11434/v1"
DEFAULT_CAPTION_MODEL = "qwen2.5vl:3b"

_VISION_PROMPT = (
    "Output ONLY two short lines in English with no preamble or markdown:\n"
    "EN: 1-2 factual sentences describing the photo.\n"
    "Objects: short comma-separated list of clearly visible physical objects. "
    "Only list items you can clearly see; never invent or assume anything."
)

_TRANSLATE_PROMPT = (
    "Translate the following photo description into natural, everyday Italian "
    "(e.g. use common household words). Output ONLY the Italian translation, no preamble."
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

    def _chat(self, messages: list[dict], max_tokens: int) -> str:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload = {
            "model": self.model_id,
            "temperature": 0.0,
            "max_tokens": max_tokens,
            "reasoning_effort": "none",
            "messages": messages,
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
        return " ".join(text.split())

    def caption_image(self, image_bytes: bytes) -> str:
        b64 = base64.b64encode(image_bytes).decode("ascii")
        en = self._chat(
            [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": _VISION_PROMPT},
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
                        },
                    ],
                }
            ],
            max_tokens=160,
        )
        if not en:
            return ""
        try:
            it = self._chat(
                [
                    {"role": "system", "content": _TRANSLATE_PROMPT},
                    {"role": "user", "content": en},
                ],
                max_tokens=160,
            )
        except (httpx.HTTPError, KeyError, IndexError, ValueError):
            it = ""
        combined = f"{en} | IT: {it}" if it else en
        return combined[:1000]
