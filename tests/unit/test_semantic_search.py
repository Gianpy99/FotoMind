"""Unit tests for EPIC 5: vector math, AI query parser, worker embed job, semantic search API."""

import io
import uuid
from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient

from fotomind.api.deps import get_embedder
from fotomind.modules.ai.query_parser import parse_search_query
from fotomind.modules.search.vectors import pack_vector, rank_embeddings
from fotomind.workers.api import WorkerApi
from fotomind.workers.captioner import run_caption_job
from fotomind.workers.config import WorkerSettings
from fotomind.workers.embedder import run_embed_job

Image = pytest.importorskip("PIL.Image")


class FakeEmbedder:
    """Deterministic 16-dim embedder for fast, offline tests."""

    model_id = "onnx-community/siglip2-base-patch16-224-ONNX"
    dim = 16

    def embed_text(self, text: str) -> list[float]:
        lower = text.lower()
        if "beach" in lower or "mare" in lower:
            return [1.0, 0.0] + [0.0] * 14
        if "baby" in lower or "bimbo" in lower:
            return [0.0, 1.0] + [0.0] * 14
        return [0.0, 0.0, 1.0] + [0.0] * 13

    def embed_image(self, image_bytes: bytes) -> list[float]:
        with Image.open(io.BytesIO(image_bytes)) as img:
            r, _g, b = img.convert("RGB").getpixel((0, 0))
        if b > r:
            return [1.0, 0.0] + [0.0] * 14  # blue -> beach/mare
        return [0.0, 1.0] + [0.0] * 14  # red -> baby/bimbo


def test_vector_pack_and_rank() -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    va = pack_vector([3.0, 4.0, 0.0, 0.0])
    vb = pack_vector([0.0, 0.0, 1.0, 0.0])
    ranked = rank_embeddings([0.6, 0.8, 0.0, 0.0], [(a, va), (b, vb)], min_score=0.5)
    assert len(ranked) == 1
    assert ranked[0][0] == a
    assert ranked[0][1] == pytest.approx(1.0, abs=1e-4)


def test_query_parser_disabled_and_openai_compat() -> None:
    off = parse_search_query("bimbo che ride", api_url=None, api_key=None, model="gpt-4o-mini")
    assert off.provider == "none"
    assert off.semantic_query == "bimbo che ride"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/chat/completions")
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": (
                                '```json\n{"semantic_query": "sunset", "keyword_query": null,'
                                ' "min_rating": 4, "date_from": "2020-06-01",'
                                ' "date_to": "2020-08-31", "place": "Rome"}\n```'
                            )
                        }
                    }
                ]
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as mock_http:
        parsed = parse_search_query(
            "best sunset photos in Rome summer 2020",
            api_url="http://llm.local/v1",
            api_key="secret",
            model="qwen2.5",
            today=date(2026, 12, 16),
            client=mock_http,
        )
    assert parsed.provider == "openai_compat"
    assert parsed.min_rating == 4
    assert parsed.date_from == date(2020, 6, 1)
    assert parsed.date_to == date(2020, 8, 31)
    assert parsed.place == "Rome"
    assert parsed.semantic_query == "sunset"


def test_query_parser_falls_back_on_error() -> None:
    def boom(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="unavailable")

    with httpx.Client(transport=httpx.MockTransport(boom)) as mock_http:
        parsed = parse_search_query(
            "sunset", api_url="http://llm.local/v1", api_key=None, model="m", client=mock_http
        )
    assert parsed.provider == "fallback"
    assert parsed.semantic_query == "sunset"


def _jpeg_bytes(color: tuple[int, int, int]) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), color).save(buf, "JPEG")
    return buf.getvalue()


def test_embed_job_and_semantic_search_end_to_end(db_client: TestClient) -> None:
    fake = FakeEmbedder()
    db_client.app.dependency_overrides[get_embedder] = lambda: fake
    try:
        api = WorkerApi(db_client)
        settings = WorkerSettings(worker_host="pc", batch_size=10, _env_file=None)
        root = api.register_root("pc", "D:/Photos", "Photos", None)

        ing = api.ingest(
            root["id"],
            [
                {
                    "relative_path": "2024/img_blue.jpg",
                    "size_bytes": 500,
                    "mtime": "2024-07-14T10:00:00Z",
                    "sha256": "a" * 64,
                    "mime_type": "image/jpeg",
                    "asset_type": "photo",
                    "role": "original",
                    "captured_at": "2024-07-14T10:00:00Z",
                },
                {
                    "relative_path": "2024/img_red.jpg",
                    "size_bytes": 500,
                    "mtime": "2024-07-15T10:00:00Z",
                    "sha256": "b" * 64,
                    "mime_type": "image/jpeg",
                    "asset_type": "photo",
                    "role": "original",
                    "captured_at": "2024-07-15T10:00:00Z",
                },
            ],
            [],
        )
        ids = {f["relative_path"]: f["asset_id"] for f in ing["files"]}
        api.put_thumbnail(ids["2024/img_blue.jpg"], _jpeg_bytes((10, 40, 220)))
        api.put_thumbnail(ids["2024/img_red.jpg"], _jpeg_bytes((220, 30, 30)))

        # Status before indexing.
        st0 = db_client.get("/api/v1/search/status").json()
        assert st0["total"] == 2
        assert st0["indexed"] == 0

        # Queue and run embed_library job on worker.
        queued = db_client.post("/api/v1/search/reindex", json={"force": False})
        assert queued.status_code == 202
        job = api.claim("pc", "pc:1")
        assert job is not None and job["job_type"] == "embed_library"
        done = run_embed_job(api, settings, "pc:1", job, provider=fake)
        assert done["status"] == "succeeded", done
        assert done["result"]["embedded"] == 2

        st1 = db_client.get("/api/v1/search/status").json()
        assert st1["indexed"] == 2

        # Italian semantic query matches the blue ("mare") image, not the red one.
        res = db_client.get("/api/v1/search/semantic", params={"q": "tramonto al mare"}).json()
        assert res["semantic_used"] is True
        assert [h["asset"]["display_name"] for h in res["items"]] == ["img_blue.jpg"]
        assert res["items"][0]["match"] == "semantic"

        # English semantic query matches the red ("baby") image.
        res2 = db_client.get("/api/v1/search/semantic", params={"q": "baby smiling"}).json()
        assert [h["asset"]["display_name"] for h in res2["items"]] == ["img_red.jpg"]

        # Force re-index clears old vectors and queues a fresh job.
        re = db_client.post("/api/v1/search/reindex", json={"force": True})
        assert re.status_code == 202
        assert db_client.get("/api/v1/search/status").json()["indexed"] == 0
    finally:
        db_client.app.dependency_overrides.pop(get_embedder, None)


class FakeCaptioner:
    model_id = "qwen2.5vl:3b"

    def caption_image(self, image_bytes: bytes) -> str:
        with Image.open(io.BytesIO(image_bytes)) as img:
            r, _g, b = img.convert("RGB").getpixel((0, 0))
        if b > r:
            return "Sleeping baby on a playmat with a wooden smoking pipe. Neonato con una pipa."
        return "Smiling baby lying on a white blanket. Neonato che sorride."


def test_caption_job_and_idf_weighted_search(db_client: TestClient) -> None:
    fake_emb = FakeEmbedder()
    db_client.app.dependency_overrides[get_embedder] = lambda: fake_emb
    try:
        api = WorkerApi(db_client)
        settings = WorkerSettings(worker_host="pc", batch_size=10, _env_file=None)
        root = api.register_root("pc", "D:/Photos", "Photos", None)

        ing = api.ingest(
            root["id"],
            [
                {
                    "relative_path": "2024/pipe_baby.jpg",
                    "size_bytes": 500,
                    "mtime": "2024-07-14T10:00:00Z",
                    "sha256": "c" * 64,
                    "mime_type": "image/jpeg",
                    "asset_type": "photo",
                    "role": "original",
                    "captured_at": "2024-07-14T10:00:00Z",
                },
                {
                    "relative_path": "2024/smiling_baby.jpg",
                    "size_bytes": 500,
                    "mtime": "2024-07-15T10:00:00Z",
                    "sha256": "d" * 64,
                    "mime_type": "image/jpeg",
                    "asset_type": "photo",
                    "role": "original",
                    "captured_at": "2024-07-15T10:00:00Z",
                },
            ],
            [],
        )
        ids = {f["relative_path"]: f["asset_id"] for f in ing["files"]}
        api.put_thumbnail(ids["2024/pipe_baby.jpg"], _jpeg_bytes((10, 40, 220)))
        api.put_thumbnail(ids["2024/smiling_baby.jpg"], _jpeg_bytes((220, 30, 30)))

        # Queue and run caption_library job.
        resp = db_client.post("/api/v1/search/caption", json={"force": False})
        assert resp.status_code == 202
        job = api.claim("pc", "pc:1")
        assert job is not None and job["job_type"] == "caption_library"
        done = run_caption_job(api, settings, "pc:1", job, provider=FakeCaptioner())
        assert done["status"] == "succeeded", done
        assert done["result"]["captioned"] == 2
        assert db_client.get("/api/v1/search/status").json()["captioned"] == 2

        # "bimbo con pipa": "pipa" is rare (1/2) so pipe_baby ranks #1!
        res = db_client.get("/api/v1/search/semantic", params={"q": "bimbo con pipa"}).json()
        assert res["items"][0]["asset"]["display_name"] == "pipe_baby.jpg"

        # "baby with pipe": matches both "baby" and "pipe" -> pipe_baby ranks #1!
        res2 = db_client.get("/api/v1/search/semantic", params={"q": "baby with pipe"}).json()
        assert res2["items"][0]["asset"]["display_name"] == "pipe_baby.jpg"
    finally:
        db_client.app.dependency_overrides.pop(get_embedder, None)
