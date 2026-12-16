"""Semantic-embedding worker job (EPIC 5.4).

Embeds from each asset's 512 px thumbnail served by the API, so RAWs and videos are indexed
in milliseconds without re-demosaicing or decoding originals.
"""

import logging
import time
from collections import Counter
from collections.abc import Callable
from typing import Any

from fotomind.modules.ai.embeddings import EmbeddingProvider, Siglip2OnnxProvider
from fotomind.workers.api import WorkerApi
from fotomind.workers.config import WorkerSettings

logger = logging.getLogger(__name__)

PROGRESS_EVERY_S = 2.0
MAX_ERROR_SAMPLES = 20


class EmbedCancelledError(Exception):
    pass


def run_embed_job(
    api: WorkerApi,
    settings: WorkerSettings,
    worker_id: str,
    job: dict,
    *,
    provider: EmbeddingProvider | None = None,
    echo: Callable[[str], None] = lambda _msg: None,
) -> dict:
    """Compute and upload semantic embeddings for every asset missing one."""
    job_id = job["id"]
    params = job.get("params") or {}
    model_id = str(params.get("model_id") or settings.semantic_model_id)
    embedder = provider or Siglip2OnnxProvider(
        cache_dir=settings.cache_dir / "models", model_id=model_id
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
        message = f"{done} embedded ({model_id.rsplit('/', 1)[-1]})"
        if api.progress(job_id, worker_id, done, None, message):
            raise EmbedCancelledError
        echo(f"  {message}")

    try:
        heartbeat(0, force=True)
        while True:
            batch = api.pending_embeddings(model_id, limit=settings.batch_size)
            batch = [item for item in batch if item["asset_id"] not in failed_ids]
            if not batch:
                break
            for item in batch:
                asset_id = item["asset_id"]
                try:
                    data = api.get_bytes(item["thumbnail_url"])
                    vector = embedder.embed_image(data)
                    api.put_embedding(asset_id, model_id, vector)
                    stats["embedded"] += 1
                except Exception as exc:
                    failed_ids.add(asset_id)
                    stats["errors"] += 1
                    if len(errors) < MAX_ERROR_SAMPLES:
                        errors.append(f"{asset_id}: {type(exc).__name__}: {exc}"[:300])
                    logger.warning(
                        "embed.asset_failed", extra={"asset_id": asset_id, "error": str(exc)}
                    )
                heartbeat(stats["embedded"])
        heartbeat(stats["embedded"], force=True)
    except EmbedCancelledError:
        echo("  cancelled")
        return api.complete(
            job_id,
            worker_id,
            False,
            error="Cancelled",
            result={"model_id": model_id, **stats},
        )

    result: dict[str, Any] = {"model_id": model_id, **stats}
    if errors:
        result["error_samples"] = errors
    return api.complete(job_id, worker_id, True, result=result)
