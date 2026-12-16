"""Opt-in AI search query parser (ADR-0005: disabled by default, OpenAI-compatible / Ollama).

Turns natural-language queries like "best photos in Rome from summer 2020" into structured
library filters plus a clean visual search prompt. Never sends photos or file paths — only
the user's search text.
"""

import json
import logging
import re
from datetime import date
from typing import Literal

import httpx
from pydantic import BaseModel, Field, ValidationError

from fotomind.domain.enums import AssetType

logger = logging.getLogger(__name__)

_CODE_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.DOTALL)

_SYSTEM_PROMPT = """You parse a photo-library search query into JSON filters.
Today is {today}. The user may write in Italian or English.
Return ONLY a JSON object with these optional keys:
- "semantic_query": string or null (visual description, e.g. "baby smiling on blanket")
- "keyword_query": string or null (short place/tag/camera/name keyword, or null if purely visual)
- "min_rating": integer 1..5 or null (e.g. "best"/"preferite" -> 4)
- "date_from": "YYYY-MM-DD" or null (inclusive start date, e.g. "summer 2020" -> "2020-06-01")
- "date_to": "YYYY-MM-DD" or null (inclusive end date, e.g. "summer 2020" -> "2020-08-31")
- "asset_type": "photo" | "video" | null
- "place": string or null (city/country/location name if mentioned)
Never invent filters that were not implied by the query."""


class ParsedSearchQuery(BaseModel):
    semantic_query: str | None = None
    keyword_query: str | None = None
    min_rating: int | None = Field(default=None, ge=1, le=5)
    date_from: date | None = None
    date_to: date | None = None
    asset_type: AssetType | None = None
    place: str | None = None
    provider: Literal["none", "openai_compat", "fallback"] = "none"
    model: str | None = None


def _extract_json(text: str) -> dict:
    cleaned = _CODE_FENCE.sub("", text.strip()).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        cleaned = cleaned[start : end + 1]
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise ValueError("expected JSON object")
    return data


def parse_search_query(
    query: str,
    *,
    api_url: str | None,
    api_key: str | None,
    model: str,
    timeout_s: float = 8.0,
    today: date | None = None,
    client: httpx.Client | None = None,
) -> ParsedSearchQuery:
    """Parse ``query`` via an OpenAI-compatible chat endpoint if configured, else pass through."""
    text = query.strip()
    if not text or not api_url:
        return ParsedSearchQuery(
            semantic_query=text or None,
            keyword_query=text or None,
            provider="none",
        )

    ref_date = (today or date.today()).isoformat()
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    payload = {
        "model": model,
        "temperature": 0,
        "messages": [
            {"role": "system", "content": _SYSTEM_PROMPT.format(today=ref_date)},
            {"role": "user", "content": text},
        ],
    }

    try:
        if client is not None:
            resp = client.post(
                f"{api_url.rstrip('/')}/chat/completions",
                json=payload,
                headers=headers,
                timeout=timeout_s,
            )
        else:
            with httpx.Client(timeout=timeout_s) as owned:
                resp = owned.post(
                    f"{api_url.rstrip('/')}/chat/completions",
                    json=payload,
                    headers=headers,
                )
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"]
        parsed = _extract_json(content)
        return ParsedSearchQuery.model_validate(
            {
                "semantic_query": parsed.get("semantic_query"),
                "keyword_query": parsed.get("keyword_query"),
                "min_rating": parsed.get("min_rating"),
                "date_from": parsed.get("date_from"),
                "date_to": parsed.get("date_to"),
                "asset_type": parsed.get("asset_type"),
                "place": parsed.get("place"),
                "provider": "openai_compat",
                "model": model,
            }
        )
    except (httpx.HTTPError, KeyError, IndexError, ValueError, ValidationError) as exc:
        logger.warning("ai.query_parser.failed", extra={"error": str(exc), "model": model})
        return ParsedSearchQuery(
            semantic_query=text,
            keyword_query=text,
            provider="fallback",
            model=model,
        )
