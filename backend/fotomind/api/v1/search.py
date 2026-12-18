"""Semantic & smart AI search endpoints (EPIC 5)."""

import logging
import math
import re
import uuid
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Query, status
from pydantic import BaseModel
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import selectinload

from fotomind.api.auth import UserDep
from fotomind.api.deps import DbDep, EmbedderDep, SettingsDep
from fotomind.api.v1.library import _search_condition, asset_filters
from fotomind.api.v1.schemas import AssetSummary, JobOut
from fotomind.application import jobs as job_service
from fotomind.domain.enums import AssetType, Availability
from fotomind.infrastructure.db.models import AssetEmbedding, MediaAsset
from fotomind.modules.ai.query_parser import ParsedSearchQuery, parse_search_query
from fotomind.modules.search.vectors import rank_embeddings

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/search", tags=["search"])

SearchMode = Literal["hybrid", "semantic", "keyword"]
# SigLIP 2 uses sigmoid contrastive loss: good matches typically score ~0.09..0.25.
# Keep hits >= 0.08 and within 82% of the top match so generic words don't return everything.
MIN_SEMANTIC_SCORE = 0.08
MIN_SEMANTIC_RATIO = 0.82

_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "at",
        "by",
        "con",
        "da",
        "dal",
        "dalla",
        "de",
        "degli",
        "dei",
        "del",
        "della",
        "delle",
        "di",
        "e",
        "for",
        "from",
        "gli",
        "i",
        "il",
        "in",
        "is",
        "la",
        "le",
        "lo",
        "nel",
        "nella",
        "of",
        "on",
        "or",
        "per",
        "su",
        "sul",
        "sulla",
        "the",
        "to",
        "un",
        "una",
        "uno",
        "with",
    }
)
_WORD_RE = re.compile(r"[0-9A-Za-zÀ-ÖØ-öø-ÿ]{2,}")


def _content_terms(text: str) -> list[str]:
    words = [w.lower() for w in _WORD_RE.findall(text)]
    filtered = [w for w in words if w not in _STOPWORDS]
    # Deduplicate preserving order, capped at 8 terms.
    seen: set[str] = set()
    out: list[str] = []
    for w in filtered or words:
        if w not in seen:
            seen.add(w)
            out.append(w)
            if len(out) >= 8:
                break
    return out


class SearchStatus(BaseModel):
    semantic_enabled: bool
    model_id: str
    indexed: int
    captioned: int = 0
    total: int
    ai_parser_enabled: bool
    ai_parser_model: str | None = None


class ReindexRequest(BaseModel):
    force: bool = False


class SemanticSearchHit(BaseModel):
    asset: AssetSummary
    score: float
    match: Literal["semantic", "keyword", "both"]


class SemanticSearchPage(BaseModel):
    items: list[SemanticSearchHit]
    total: int
    model_id: str
    semantic_used: bool
    parsed: ParsedSearchQuery


@router.get("/status", response_model=SearchStatus)
def search_status(db: DbDep, settings: SettingsDep, _user: UserDep) -> SearchStatus:
    total = (
        db.scalar(
            select(func.count())
            .select_from(MediaAsset)
            .where(MediaAsset.thumbnail_sha256.is_not(None))
        )
        or 0
    )
    indexed = (
        db.scalar(
            select(func.count())
            .select_from(AssetEmbedding)
            .where(AssetEmbedding.model_id == settings.semantic_model_id)
        )
        or 0
    )
    captioned = (
        db.scalar(
            select(func.count()).select_from(MediaAsset).where(MediaAsset.ai_caption.is_not(None))
        )
        or 0
    )
    return SearchStatus(
        semantic_enabled=settings.semantic_search_enabled,
        model_id=settings.semantic_model_id,
        indexed=indexed,
        captioned=captioned,
        total=total,
        ai_parser_enabled=settings.ai_query_api_url is not None,
        ai_parser_model=settings.ai_query_model if settings.ai_query_api_url else None,
    )


@router.post("/reindex", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
def trigger_reindex(
    db: DbDep,
    settings: SettingsDep,
    user: UserDep,
    body: ReindexRequest | None = None,
) -> JobOut:
    """Queue an embed_library job for the PC worker; with force=true, clears old vectors first."""
    force = bool(body.force) if body else False
    if force:
        db.execute(
            delete(AssetEmbedding).where(AssetEmbedding.model_id == settings.semantic_model_id)
        )
    job = job_service.queue_embed(db, settings.semantic_model_id, force, user.username)
    db.commit()
    return JobOut.model_validate(job)


@router.post("/caption", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
def trigger_caption(
    db: DbDep,
    user: UserDep,
    body: ReindexRequest | None = None,
) -> JobOut:
    """Queue a caption_library job for the PC worker; with force=true, clears old captions first."""
    force = bool(body.force) if body else False
    if force:
        db.execute(
            update(MediaAsset)
            .values(ai_caption=None, ai_caption_model=None)
            .execution_options(synchronize_session=False)
        )
    job = job_service.queue_caption(db, force, user.username)
    db.commit()
    return JobOut.model_validate(job)


@router.get("/semantic", response_model=SemanticSearchPage)
def semantic_search(
    q: Annotated[str, Query(min_length=1, max_length=300)],
    db: DbDep,
    settings: SettingsDep,
    embedder: EmbedderDep,
    _user: UserDep,
    mode: SearchMode = "hybrid",
    use_ai: bool = True,
    limit: Annotated[int, Query(ge=1, le=200)] = 60,
    asset_type: AssetType | None = None,
    availability: Availability | None = None,
    storage_root_id: uuid.UUID | None = None,
    min_rating: Annotated[int | None, Query(ge=0, le=5)] = None,
    tag: Annotated[list[str] | None, Query()] = None,
    album_id: uuid.UUID | None = None,
    camera: Annotated[str | None, Query(max_length=200)] = None,
    date_from: date | None = None,
    date_to: date | None = None,
    located: bool | None = None,
) -> SemanticSearchPage:
    """Hybrid semantic (SigLIP 2) + keyword search, with optional AI query understanding."""
    parsed = (
        parse_search_query(
            q,
            api_url=settings.ai_query_api_url,
            api_key=(
                settings.ai_query_api_key.get_secret_value() if settings.ai_query_api_key else None
            ),
            model=settings.ai_query_model,
            timeout_s=settings.ai_query_timeout_s,
        )
        if use_ai
        else ParsedSearchQuery(semantic_query=q.strip(), keyword_query=q.strip(), provider="none")
    )

    eff_type = asset_type or parsed.asset_type
    eff_rating = min_rating if min_rating is not None else parsed.min_rating
    eff_from = date_from or parsed.date_from
    eff_to = date_to or parsed.date_to

    base_filters = asset_filters(
        asset_type=eff_type,
        availability=availability,
        storage_root_id=storage_root_id,
        q=None,
        min_rating=eff_rating,
        tag=tag,
        album_id=album_id,
        camera=camera,
        date_from=eff_from,
        date_to=eff_to,
        located=located,
    )

    keyword_scores: dict[uuid.UUID, float] = {}
    kw_parts = [p for p in (parsed.keyword_query, parsed.place) if p]
    kw_text = " ".join(kw_parts).strip() or (q.strip() if parsed.provider == "none" else "")
    if mode in ("hybrid", "keyword") and kw_text:
        terms = _content_terms(kw_text)
        term_hits: dict[str, set[uuid.UUID]] = {}
        for term in terms:
            matched = set(
                db.scalars(
                    select(MediaAsset.id)
                    .where(*base_filters, _search_condition(term))
                    .limit(limit * 4)
                )
            )
            if matched:
                term_hits[term] = matched
        # Weight each matched term by rarity (IDF-like), so a specific word like "pipa"/"pipe"
        # outweighs a generic word like "baby" that appears in nearly every caption.
        for _term, matched in term_hits.items():
            weight = 1.0 / (1.0 + math.log1p(len(matched)))
            for aid in matched:
                keyword_scores[aid] = keyword_scores.get(aid, 0.0) + weight

    semantic_scores: dict[uuid.UUID, float] = {}
    semantic_used = False
    sem_text = (parsed.semantic_query or q).strip()
    if mode in ("hybrid", "semantic") and settings.semantic_search_enabled and sem_text:
        candidates = list(
            db.execute(
                select(AssetEmbedding.asset_id, AssetEmbedding.vector)
                .join(MediaAsset, MediaAsset.id == AssetEmbedding.asset_id)
                .where(AssetEmbedding.model_id == settings.semantic_model_id, *base_filters)
            )
        )
        if candidates:
            try:
                q_vec = embedder.embed_text(sem_text)
                ranked = rank_embeddings(
                    q_vec,
                    [(aid, vec) for aid, vec in candidates],
                    min_score=MIN_SEMANTIC_SCORE,
                    min_ratio=MIN_SEMANTIC_RATIO,
                    limit=limit,
                )
                semantic_scores = dict(ranked)
                semantic_used = True
            except Exception as exc:
                logger.warning("search.semantic_failed", extra={"error": str(exc)})

    # If the AI parser extracted pure filters (e.g. "best videos from 2020") with no keyword
    # or semantic hits, fall back to returning the filtered assets directly.
    has_ai_filters = any(
        v is not None
        for v in (parsed.min_rating, parsed.date_from, parsed.date_to, parsed.asset_type)
    )
    if not keyword_scores and not semantic_scores and has_ai_filters:
        fallback_ids = list(
            db.scalars(
                select(MediaAsset.id)
                .where(*base_filters)
                .order_by(MediaAsset.sort_at.desc(), MediaAsset.id.desc())
                .limit(limit)
            )
        )
        for rank, aid in enumerate(fallback_ids):
            keyword_scores[aid] = round(1.0 - rank * 0.001, 4)

    combined: dict[uuid.UUID, tuple[float, Literal["semantic", "keyword", "both"]]] = {}
    for aid, kw_score in keyword_scores.items():
        if aid in semantic_scores:
            combined[aid] = (round(1.0 + kw_score + semantic_scores[aid], 4), "both")
        else:
            combined[aid] = (round(1.0 + kw_score, 4), "keyword")
    for aid, score in semantic_scores.items():
        if aid not in keyword_scores:
            combined[aid] = (score, "semantic")

    ordered_ids = [aid for aid, _ in sorted(combined.items(), key=lambda kv: -kv[1][0])[:limit]]
    if not ordered_ids:
        return SemanticSearchPage(
            items=[],
            total=0,
            model_id=settings.semantic_model_id,
            semantic_used=semantic_used,
            parsed=parsed,
        )

    assets_by_id = {
        a.id: a
        for a in db.scalars(
            select(MediaAsset)
            .where(MediaAsset.id.in_(ordered_ids))
            .options(
                selectinload(MediaAsset.tags),
                selectinload(MediaAsset.files),
                selectinload(MediaAsset.edit_sessions),
            )
        )
    }
    hits = [
        SemanticSearchHit(
            asset=AssetSummary.from_asset(assets_by_id[aid]),
            score=combined[aid][0],
            match=combined[aid][1],
        )
        for aid in ordered_ids
        if aid in assets_by_id
    ]
    return SemanticSearchPage(
        items=hits,
        total=len(hits),
        model_id=settings.semantic_model_id,
        semantic_used=semantic_used,
        parsed=parsed,
    )
