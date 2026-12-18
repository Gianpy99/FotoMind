import io
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from fotomind.workers.api import WorkerApi
from fotomind.workers.config import WorkerSettings
from fotomind.workers.developer import run_export_job, run_render_job
from fotomind.workers.scanner import run_scan_job

Image = pytest.importorskip("PIL.Image")
tifffile = pytest.importorskip("tifffile")


@pytest.fixture
def library(tmp_path: Path) -> Path:
    root = tmp_path / "Photos"
    root.mkdir()
    pixels = (np.random.default_rng(2).random((120, 160, 3)) * 255).astype(np.uint8)
    Image.fromarray(pixels).save(root / "scene.png")
    return root


@pytest.fixture
def setup(db_client: TestClient, library: Path, tmp_path: Path):
    api = WorkerApi(db_client)
    settings = WorkerSettings(
        worker_host="pc", export_dir=tmp_path / "Exports", claim_wait_s=0, _env_file=None
    )
    root = api.register_root("pc", str(library), "Photos", None)
    api.queue_scan(root["id"])
    assert run_scan_job(api, settings, "pc:1", api.claim("pc", "pc:1"))["status"] == "succeeded"
    asset = db_client.get("/api/v1/assets").json()["items"][0]
    return api, settings, asset, root


def _session(client: TestClient, asset_id: str, **body: object) -> dict:
    resp = client.post(f"/api/v1/assets/{asset_id}/edit-sessions", json=body)
    assert resp.status_code == 201, resp.text
    return resp.json()


def _step(client: TestClient, session_id: str, **settings: object) -> dict:
    resp = client.post(f"/api/v1/edit-sessions/{session_id}/steps", json={"settings": settings})
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_history_undo_redo_reset_and_duplicate(db_client: TestClient, setup) -> None:
    _, _, asset, _ = setup
    s = _session(db_client, asset["id"])
    assert (s["name"], s["head_seq"], s["can_undo"]) == ("Version 1", 0, False)
    sid = s["id"]

    _step(db_client, sid, exposure=0.5)
    s = _step(db_client, sid, exposure=0.5, contrast=20)
    assert [st["label"] for st in s["steps"]] == ["Exposure +0.50 EV", "Contrast +20"]
    assert _step(db_client, sid, exposure=0.5, contrast=20)["head_seq"] == 2  # unchanged: no-op

    s = db_client.post(f"/api/v1/edit-sessions/{sid}/undo").json()
    assert (s["head_seq"], s["settings"]["contrast"], s["can_redo"]) == (1, 0, True)
    s = db_client.post(f"/api/v1/edit-sessions/{sid}/redo").json()
    assert s["settings"]["contrast"] == 20

    # A new edit after an undo discards the redo branch.
    db_client.post(f"/api/v1/edit-sessions/{sid}/undo")
    s = _step(db_client, sid, exposure=0.5, saturation=-30)
    assert [st["seq"] for st in s["steps"]] == [1, 2] and not s["can_redo"]
    assert s["steps"][1]["label"] == "Saturation -30"

    s = db_client.post(f"/api/v1/edit-sessions/{sid}/reset").json()
    assert s["settings"]["exposure"] == 0 and s["steps"][-1]["label"] == "Reset to original"
    s = db_client.post(f"/api/v1/edit-sessions/{sid}/head", json={"seq": 2}).json()
    assert s["settings"]["saturation"] == -30
    bad = db_client.post(f"/api/v1/edit-sessions/{sid}/head", json={"seq": 9})
    assert bad.status_code == 422

    copy = _session(db_client, asset["id"], from_session_id=sid)
    assert copy["parent_session_id"] == sid and copy["name"] == "Version 1 copy"
    assert copy["settings"]["saturation"] == -30 and len(copy["steps"]) == 1
    listed = db_client.get(f"/api/v1/assets/{asset['id']}/edit-sessions").json()
    assert {x["id"] for x in listed} == {sid, copy["id"]}

    assert db_client.delete(f"/api/v1/edit-sessions/{copy['id']}").status_code == 204
    assert db_client.get(f"/api/v1/edit-sessions/{copy['id']}").status_code == 404


def test_invalid_settings_are_rejected(db_client: TestClient, setup) -> None:
    _, _, asset, _ = setup
    sid = _session(db_client, asset["id"])["id"]
    resp = db_client.post(f"/api/v1/edit-sessions/{sid}/steps", json={"settings": {"exposure": 9}})
    assert resp.status_code == 422


def test_preview_render_job_end_to_end(db_client: TestClient, setup) -> None:
    api, settings, asset, root = setup
    sid = _session(db_client, asset["id"])["id"]
    _step(db_client, sid, exposure=1, rotate=90)

    # A queued scan is older, but the interactive preview is claimed first.
    api.queue_scan(root["id"])
    queued = db_client.post(f"/api/v1/edit-sessions/{sid}/preview", json={"max_px": 256})
    job = queued.json()["job"]
    assert job["job_type"] == "render_edit" and job["params"]["relative_path"] == "scene.png"
    again = db_client.post(f"/api/v1/edit-sessions/{sid}/preview", json={"max_px": 256})
    assert again.json()["job"]["id"] == job["id"]  # same settings: same job

    claimed = api.claim("pc", "pc:1")
    assert claimed["id"] == job["id"]
    done = run_render_job(api, settings, "pc:1", claimed)
    assert done["status"] == "succeeded", done
    assert (done["result"]["width"], done["result"]["height"]) == (
        120,
        160,
    )  # rotated, never upscaled

    s = db_client.get(f"/api/v1/edit-sessions/{sid}").json()
    assert s["preview_current"] and s["preview_engine_version"].startswith("fotomind-pipeline")
    img = db_client.get(s["preview_url"])
    assert img.headers["content-type"] == "image/jpeg"
    with Image.open(io.BytesIO(img.content)) as im:
        assert im.size == (120, 160)  # rotated, never upscaled
    current = db_client.post(f"/api/v1/edit-sessions/{sid}/preview", json={})
    assert current.json()["job"] is None

    # Changing settings makes the preview stale; a newer request supersedes a queued one.
    _step(db_client, sid, exposure=0.5, rotate=90)
    first = db_client.post(f"/api/v1/edit-sessions/{sid}/preview", json={}).json()
    assert not first["session"]["preview_current"]
    _step(db_client, sid, exposure=0.25, rotate=90)
    db_client.post(f"/api/v1/edit-sessions/{sid}/preview", json={})
    assert db_client.get(f"/api/v1/jobs/{first['job']['id']}").json()["status"] == "cancelled"


def test_export_writes_file_and_records_metadata(
    db_client: TestClient, setup, tmp_path: Path
) -> None:
    api, settings, asset, _ = setup
    sid = _session(db_client, asset["id"], name="Warm")["id"]
    _step(db_client, sid, temperature=30)

    resp = db_client.post(
        "/api/v1/exports", json={"session_id": sid, "format": "tiff", "bit_depth": 16}
    )
    assert resp.status_code == 202, resp.text
    done = run_export_job(api, settings, "pc:1", api.claim("pc", "pc:1"))
    assert done["status"] == "succeeded", done

    exports = db_client.get("/api/v1/exports", params={"asset_id": asset["id"]}).json()
    assert len(exports) == 1
    record = exports[0]
    path = Path(record["path"])
    assert path.parent == tmp_path / "Exports" and path.name.startswith("scene_Warm_")
    assert (record["format"], record["bit_depth"], record["colour_space"]) == ("tiff", 16, "sRGB")
    assert (record["width"], record["height"], record["engine"]) == (160, 120, "libraw")
    assert record["settings"]["temperature"] == 30 and record["size_bytes"] == path.stat().st_size
    assert tifffile.imread(path).dtype == np.uint16

    # A second export never overwrites the first.
    db_client.post("/api/v1/exports", json={"session_id": sid})
    run_export_job(api, settings, "pc:1", api.claim("pc", "pc:1"))
    assert len(list((tmp_path / "Exports").iterdir())) == 2

    jpeg16 = db_client.post("/api/v1/exports", json={"session_id": sid, "bit_depth": 16})
    assert jpeg16.status_code == 422


def test_export_refuses_folder_inside_a_storage_root(
    db_client: TestClient, setup, library: Path
) -> None:
    api, settings, asset, _ = setup
    sid = _session(db_client, asset["id"])["id"]
    db_client.post("/api/v1/exports", json={"session_id": sid})
    inside = settings.model_copy(update={"export_dir": library / "exports"})
    done = run_export_job(api, inside, "pc:1", api.claim("pc", "pc:1"))
    assert done["status"] == "failed" and "inside the storage root" in done["error"]
    assert not (library / "exports").exists()
