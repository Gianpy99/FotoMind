"""Portable vector packing and cosine-similarity ranking (ADR-0006: no pgvector required)."""

import uuid
from collections.abc import Sequence

import numpy as np


def normalise(values: Sequence[float]) -> np.ndarray:
    """Return a unit-length float32 numpy vector."""
    arr = np.asarray(values, dtype=np.float32)
    if arr.ndim != 1 or arr.size == 0:
        raise ValueError("embedding must be a non-empty 1-D vector")
    if not np.all(np.isfinite(arr)):
        raise ValueError("embedding contains NaN or Inf")
    norm = float(np.linalg.norm(arr))
    if norm == 0.0:
        raise ValueError("embedding vector has zero norm")
    return arr / norm


def pack_vector(values: Sequence[float]) -> bytes:
    """L2-normalise and pack into little-endian float32 bytes."""
    unit = normalise(values)
    return unit.astype("<f4", copy=False).tobytes()


def unpack_vector(data: bytes) -> np.ndarray:
    return np.frombuffer(data, dtype="<f4")


def rank_embeddings(
    query: Sequence[float],
    candidates: Sequence[tuple[uuid.UUID, bytes]],
    *,
    min_score: float = 0.0,
    min_ratio: float = 0.0,
    limit: int = 100,
) -> list[tuple[uuid.UUID, float]]:
    """Rank (asset_id, packed_vector) pairs by cosine similarity to ``query``."""
    if not candidates or limit <= 0:
        return []
    q = normalise(query)
    expected_bytes = q.size * 4
    valid_ids: list[uuid.UUID] = []
    rows: list[np.ndarray] = []
    for asset_id, blob in candidates:
        if len(blob) == expected_bytes:
            valid_ids.append(asset_id)
            rows.append(unpack_vector(blob))
    if not rows:
        return []
    matrix = np.vstack(rows)
    scores = matrix @ q
    order = np.argsort(-scores)
    top_score = float(scores[order[0]])
    cutoff = max(min_score, top_score * min_ratio) if min_ratio > 0 else min_score
    results: list[tuple[uuid.UUID, float]] = []
    for idx in order:
        score = float(scores[idx])
        if score < cutoff:
            break
        results.append((valid_ids[int(idx)], round(score, 4)))
        if len(results) >= limit:
            break
    return results
