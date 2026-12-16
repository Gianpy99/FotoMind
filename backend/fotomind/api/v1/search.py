"""Semantic & smart AI search endpoints (EPIC 5)."""

import logging
import uuid
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Query, status
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.orm import selectinload

from fotomind.api.auth import UserDep
from fotomind.api.deps import DbDep, EmbedderDep, SettingsDep
from fotomind.api.v1.library import asset_filters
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


class SearchStatus(BaseModel):
    semantic_enabled: bool
    model_id: str
    indexed: int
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
    return SearchStatus(
        semantic_enabled=settings.semantic_search_enabled,
        model_id=settings.semantic_model_id,
        indexed=indexed,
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

    keyword_ids: list[uuid.UUID] = []
    kw_parts = [p for p in (parsed.keyword_query, parsed.place) if p]
    kw_text = " ".join(kw_parts).strip() or (q.strip() if parsed.provider == "none" else "")
    if mode in ("hybrid", "keyword") and kw_text:
        kw_filters = asset_filters(
            asset_type=eff_type,
            availability=availability,
            storage_root_id=storage_root_id,
            q=kw_text,
            min_rating=eff_rating,
            tag=tag,
            album_id=album_id,
            camera=camera,
            date_from=eff_from,
            date_to=eff_to,
            located=located,
        )
        keyword_ids = list(
            db.scalars(
                select(MediaAsset.id)
                .where(*kw_filters)
                .order_by(MediaAsset.sort_at.desc(), MediaAsset.id.desc())
                .limit(limit)
            )
        )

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
    if not keyword_ids and not semantic_scores and has_ai_filters:
        keyword_ids = list(
            db.scalars(
                select(MediaAsset.id)
                .where(*base_filters)
                .order_by(MediaAsset.sort_at.desc(), MediaAsset.id.desc())
                .limit(limit)
            )
        )

    keyword_set = set(keyword_ids)
    combined: dict[uuid.UUID, tuple[float, Literal["semantic", "keyword", "both"]]] = {}
    for rank, aid in enumerate(keyword_ids):
        # Preserve recency ordering among keyword matches while letting strong semantic hits mix in.
        kw_score = round(1.0 - rank * 0.001, 4)
        if aid in semantic_scores:
            combined[aid] = (round(kw_score + semantic_scores[aid], 4), "both")
        else:
            combined[aid] = (kw_score, "keyword")
    for aid, score in semantic_scores.items():
        if aid not in keyword_set:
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
            .options(selectinload(MediaAsset.tags), selectinload(MediaAsset.files))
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
