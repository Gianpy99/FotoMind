"""Vision-LLM auto-captioning worker job (ADR-0005).

Captions each asset from its 512 px thumbnail using local Ollama (or an OpenAI-compatible
Vision API), so originals and file paths never leave the PC.
"""

import logging
import time
from collections import Counter
from collections.abc import Callable
from typing import Any

from fotomind.modules.ai.captioner import CaptionProvider, OpenAICompatVisionCaptioner
from fotomind.workers.api import WorkerApi
from fotomind.workers.config import WorkerSettings

logger = logging.getLogger(__name__)

PROGRESS_EVERY_S = 2.0
MAX_ERROR_SAMPLES = 20


class CaptionCancelledError(Exception):
    pass


def run_caption_job(
    api: WorkerApi,
    settings: WorkerSettings,
    worker_id: str,
    job: dict,
    *,
    provider: CaptionProvider | None = None,
    echo: Callable[[str], None] = lambda _msg: None,
) -> dict:
    """Generate and upload bilingual AI captions for every asset missing one."""
    job_id = job["id"]
    captioner = provider or OpenAICompatVisionCaptioner(
        api_url=settings.caption_api_url,
        model_id=settings.caption_model,
        api_key=(settings.caption_api_key.get_secret_value() if settings.caption_api_key else None),
    )

    stats: Counter[str] = Counter()
    errors: list[str] = []
    failed_ids: set[str] = set()
    last_progress = 0.0

    def heartbeat(done: int, force: bool = False) -> None:
        nonlocal last_progress
        if not force and time.monotonic() - last_progress < PROGRESS_EVERY_S:
            return
        last_progress = time.monotonic()
        message = f"{done} captioned ({captioner.model_id})"
        if api.progress(job_id, worker_id, done, None, message):
            raise CaptionCancelledError
        echo(f"  {message}")

    try:
        heartbeat(0, force=True)
        while True:
            batch = api.pending_captions(limit=settings.batch_size)
            batch = [item for item in batch if item["asset_id"] not in failed_ids]
            if not batch:
                break
            for item in batch:
                asset_id = item["asset_id"]
                try:
                    data = api.get_bytes(item["thumbnail_url"])
                    caption = captioner.caption_image(data)
                    if caption:
                        api.put_caption(asset_id, captioner.model_id, caption)
                        stats["captioned"] += 1
                    else:
                        failed_ids.add(asset_id)
                        stats["errors"] += 1
                except Exception as exc:
                    failed_ids.add(asset_id)
                    stats["errors"] += 1
                    if len(errors) < MAX_ERROR_SAMPLES:
                        errors.append(f"{asset_id}: {type(exc).__name__}: {exc}"[:300])
                    logger.warning(
                        "caption.asset_failed", extra={"asset_id": asset_id, "error": str(exc)}
                    )
                heartbeat(stats["captioned"])
        heartbeat(stats["captioned"], force=True)
    except CaptionCancelledError:
        echo("  cancelled")
        return api.complete(
            job_id,
            worker_id,
            False,
            error="Cancelled",
            result={"model_id": captioner.model_id, **stats},
        )

    result: dict[str, Any] = {"model_id": captioner.model_id, **stats}
    if errors:
        result["error_samples"] = errors
    return api.complete(job_id, worker_id, True, result=result)
