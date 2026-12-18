import io
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from fotomind.modules.imaging.auto import auto_settings
from fotomind.workers.api import WorkerApi
from fotomind.workers.config import WorkerSettings
from fotomind.workers.developer import run_analyse_job, run_auto_develop_job
from fotomind.workers.scanner import run_scan_job


def _scene(seed: int = 1) -> np.ndarray:
    """A textured, roughly neutral scene-linear image with mid-grey median."""
    rng = np.random.default_rng(seed)
    grey = rng.uniform(0.02, 0.5, (96, 128, 1)) ** 1.5
    return np.repeat(grey, 3, axis=2).astype(np.float32)


def test_dark_scene_is_brightened_and_bright_scene_darkened() -> None:
    assert auto_settings(_scene() * 0.1, raw=True).exposure > 0.5
    assert auto_settings(_scene() * 8, raw=True).exposure < -0.5


def test_clipped_scene_recovers_highlights() -> None:
    linear = _scene()
    linear[:30] = 4.0  # a blown sky
    assert auto_settings(linear, raw=True).highlights < 0


def test_blue_cast_is_warmed_and_green_cast_gets_magenta() -> None:
    # Mild casts (a strongly coloured scene is left alone on purpose).
    blue = _scene() * np.array([0.88, 1.0, 1.12], dtype=np.float32)
    green = _scene() * np.array([0.92, 1.12, 0.92], dtype=np.float32)
    assert auto_settings(blue, raw=True).temperature > 5
    assert auto_settings(green, raw=True).tint > 5
    assert auto_settings(_scene(), raw=True).temperature == pytest.approx(0, abs=2)


def test_rendered_files_get_gentler_corrections() -> None:
    dark = _scene() * 0.1
    assert 0 < auto_settings(dark, raw=False).exposure < auto_settings(dark, raw=True).exposure


Image = pytest.importorskip("PIL.Image")


def test_scan_queues_auto_develop_and_worker_creates_auto_version(
    db_app_factory, tmp_path: Path
) -> None:
    library = tmp_path / "Photos"
    library.mkdir()
    pixels = (np.random.default_rng(2).random((120, 160, 3)) * 120).astype(np.uint8)
    Image.fromarray(pixels).save(library / "scene.png")
    (library / "clip.mp4").write_bytes(b"\x00" * 64)
    settings = WorkerSettings(worker_host="pc", claim_wait_s=0, _env_file=None)

    with TestClient(db_app_factory(auto_develop_on_import=True)) as client:
        api = WorkerApi(client)
        root = api.register_root("pc", str(library), "Photos", None)
        api.queue_scan(root["id"])
        assert run_scan_job(api, settings, "pc:1", api.claim("pc", "pc:1"))["status"] == (
            "succeeded"
        )
        photo = next(
            a for a in client.get("/api/v1/assets").json()["items"] if a["asset_type"] == "photo"
        )

        job = api.claim("pc", "pc:1")
        assert job["job_type"] == "auto_develop"
        assert job["params"]["asset_ids"] == [photo["id"]]  # only new photos, not the video
        done = run_auto_develop_job(api, settings, "pc:1", job)
        assert done["status"] == "succeeded", done
        assert done["result"]["developed"] == 1 and done["result"]["errors"] == 0

        [auto] = client.get(f"/api/v1/assets/{photo['id']}/edit-sessions").json()
        assert auto["name"] == "Auto" and auto["preview_current"]
        assert auto["steps"][0]["label"] == "Auto"
        assert auto["settings"]["exposure"] > 0  # the scene is dark

        # The Library shows the developed version, with a tile-sized copy.
        listed = next(
            a for a in client.get("/api/v1/assets").json()["items"] if a["id"] == photo["id"]
        )
        assert listed["edit_session_id"] == auto["id"]
        assert listed["edit_preview_url"] == auto["preview_url"]
        tile = client.get(listed["edit_thumbnail_url"])
        assert tile.headers["content-type"] == "image/jpeg"
        with Image.open(io.BytesIO(tile.content)) as im:
            assert max(im.size) <= settings.thumbnail_px
        detail = client.get(f"/api/v1/assets/{photo['id']}").json()
        assert detail["edit_thumbnail_url"] == listed["edit_thumbnail_url"]
        assert client.delete(f"/api/v1/edit-sessions/{auto['id']}").status_code == 204
        assert client.get(f"/api/v1/assets/{photo['id']}").json()["edit_session_id"] is None
        assert client.get(listed["edit_thumbnail_url"]).status_code == 404
        recreated = api.create_auto_edit(photo["id"], {})
        assert recreated is not None  # unedited again after deleting the version
        # Already edited: the manual trigger skips it and queues nothing.
        again = client.post("/api/v1/develop/auto", json={"asset_ids": [photo["id"]]}).json()
        assert (again["job"], again["queued"], again["skipped"]) == (None, 0, 1)
        # A photo edited after queueing is left alone by the worker.
        assert api.create_auto_edit(photo["id"], {}) is None


def test_auto_button_analyses_an_edited_photo_and_returns_only_auto_fields(
    db_app_factory, tmp_path: Path
) -> None:
    library = tmp_path / "Photos"
    library.mkdir()
    pixels = (np.random.default_rng(3).random((120, 160, 3)) * 90).astype(np.uint8)
    Image.fromarray(pixels).save(library / "dark.png")
    settings = WorkerSettings(worker_host="pc", claim_wait_s=0, _env_file=None)

    with TestClient(db_app_factory(auto_develop_on_import=False)) as client:
        api = WorkerApi(client)
        root = api.register_root("pc", str(library), "Photos", None)
        api.queue_scan(root["id"])
        run_scan_job(api, settings, "pc:1", api.claim("pc", "pc:1"))
        [photo] = client.get("/api/v1/assets").json()["items"]
        # Already edited: Auto still works (unlike the batch, which only fills unedited photos).
        session = client.post(f"/api/v1/assets/{photo['id']}/edit-sessions", json={}).json()
        client.post(
            f"/api/v1/edit-sessions/{session['id']}/steps", json={"settings": {"monochrome": True}}
        )

        url = f"/api/v1/assets/{photo['id']}/develop/auto-settings"
        queued = client.post(url).json()["job"]
        assert client.post(url).json()["job"]["id"] == queued["id"]  # not queued twice
        job = api.claim("pc", "pc:1")
        assert job["id"] == queued["id"] and job["job_type"] == "analyse_edit"
        done = run_analyse_job(api, settings, "pc:1", job)
        assert done["status"] == "succeeded", done
        auto = done["result"]["settings"]
        assert auto["exposure"] > 0  # the scene is dark
        assert "monochrome" not in auto and "crop" not in auto
