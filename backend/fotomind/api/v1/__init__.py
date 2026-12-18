from fastapi import APIRouter

from fotomind.api.v1 import (
    albums,
    develop,
    health,
    library,
    places,
    search,
    session,
    storage,
    worker,
)

router = APIRouter()
router.include_router(health.router)
router.include_router(session.router)
router.include_router(library.router)
router.include_router(albums.router)
router.include_router(develop.router)
router.include_router(places.router)
router.include_router(search.router)
router.include_router(storage.router)
router.include_router(worker.router)
