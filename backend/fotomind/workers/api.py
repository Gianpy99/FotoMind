"""Typed wrapper over the FotoMind API endpoints the worker uses."""

from typing import Any

import httpx


class WorkerApi:
    def __init__(self, client: httpx.Client) -> None:
        self.client = client

    def _json(self, resp: httpx.Response) -> Any:
        if resp.is_error:
            detail = resp.text[:300]
            raise httpx.HTTPStatusError(
                f"{resp.request.method} {resp.request.url.path} -> {resp.status_code}: {detail}",
                request=resp.request,
                response=resp,
            )
        return resp.json() if resp.content else None

    def register_root(self, host: str, path: str, label: str, volume_id: str | None) -> dict:
        body = {"host": host, "path": path, "label": label, "volume_id": volume_id}
        return self._json(self.client.post("/api/v1/worker/storage-roots", json=body))

    def list_roots(self, host: str) -> list[dict]:
        resp = self.client.get("/api/v1/worker/storage-roots", params={"host": host})
        return self._json(resp)

    def relocate_root(self, root_id: str, path: str, volume_id: str | None) -> dict:
        body = {"path": path, "volume_id": volume_id}
        return self._json(self.client.patch(f"/api/v1/worker/storage-roots/{root_id}", json=body))

    def known_files(self, root_id: str) -> list[dict]:
        return self._json(self.client.get(f"/api/v1/worker/storage-roots/{root_id}/files"))

    def ingest(self, root_id: str, files: list[dict], unchanged: list[str]) -> dict:
        body = {"files": files, "unchanged": unchanged}
        resp = self.client.post(f"/api/v1/worker/storage-roots/{root_id}/ingest", json=body)
        return self._json(resp)

    def put_thumbnail(self, asset_id: str, data: bytes) -> None:
        resp = self.client.put(
            f"/api/v1/worker/assets/{asset_id}/thumbnail",
            content=data,
            headers={"Content-Type": "image/jpeg"},
        )
        self._json(resp)

    def put_preview(self, asset_id: str, data: bytes) -> None:
        resp = self.client.put(
            f"/api/v1/worker/assets/{asset_id}/preview",
            content=data,
            headers={"Content-Type": "image/jpeg"},
        )
        self._json(resp)

    def pending_embeddings(self, model_id: str, limit: int = 50) -> list[dict]:
        resp = self.client.get(
            "/api/v1/worker/embeddings/pending",
            params={"model_id": model_id, "limit": limit},
        )
        return self._json(resp)

    def put_embedding(self, asset_id: str, model_id: str, vector: list[float]) -> dict:
        resp = self.client.put(
            f"/api/v1/worker/assets/{asset_id}/embedding",
            json={"model_id": model_id, "vector": vector},
        )
        return self._json(resp)

    def get_bytes(self, url: str) -> bytes:
        resp = self.client.get(url)
        if resp.is_error:
            raise httpx.HTTPStatusError(
                f"GET {url} -> {resp.status_code}: {resp.text[:200]}",
                request=resp.request,
                response=resp,
            )
        return resp.content

    def queue_embed(self, force: bool = False) -> dict:
        return self._json(self.client.post("/api/v1/search/reindex", json={"force": force}))

    def pending_captions(self, limit: int = 50) -> list[dict]:
        resp = self.client.get("/api/v1/worker/captions/pending", params={"limit": limit})
        return self._json(resp)

    def put_caption(self, asset_id: str, model_id: str, caption: str) -> dict:
        resp = self.client.put(
            f"/api/v1/worker/assets/{asset_id}/caption",
            json={"model_id": model_id, "caption": caption},
        )
        return self._json(resp)

    def queue_caption(self, force: bool = False) -> dict:
        return self._json(self.client.post("/api/v1/search/caption", json={"force": force}))

    def queue_scan(self, root_id: str) -> dict:
        return self._json(self.client.post(f"/api/v1/storage-roots/{root_id}/scan"))

    def claim(self, host: str, worker_id: str, wait_s: float = 0) -> dict | None:
        body = {"host": host, "worker_id": worker_id, "wait_s": wait_s}
        resp = self.client.post("/api/v1/worker/jobs/claim", json=body)
        if resp.status_code == httpx.codes.NO_CONTENT:
            return None
        return self._json(resp)

    def put_edit_preview(
        self, session_id: str, data: bytes, render_key: str, engine_version: str
    ) -> None:
        resp = self.client.put(
            f"/api/v1/worker/edit-sessions/{session_id}/preview",
            params={"render_key": render_key, "engine_version": engine_version},
            content=data,
            headers={"Content-Type": "image/jpeg"},
        )
        self._json(resp)

    def put_edit_thumbnail(self, session_id: str, data: bytes) -> None:
        resp = self.client.put(
            f"/api/v1/worker/edit-sessions/{session_id}/thumbnail",
            content=data,
            headers={"Content-Type": "image/jpeg"},
        )
        self._json(resp)

    def auto_develop_sources(self, asset_ids: list[str]) -> list[dict]:
        resp = self.client.post(
            "/api/v1/worker/auto-develop/sources", json={"asset_ids": asset_ids}
        )
        return self._json(resp)

    def create_auto_edit(self, asset_id: str, settings: dict) -> dict | None:
        """Record an "Auto" version; ``None`` when the photo was edited meanwhile."""
        resp = self.client.post(
            f"/api/v1/worker/assets/{asset_id}/auto-edit", json={"settings": settings}
        )
        if resp.status_code == httpx.codes.CONFLICT:
            return None
        return self._json(resp)

    def progress(
        self, job_id: str, worker_id: str, done: int, total: int | None, message: str | None
    ) -> bool:
        body = {"worker_id": worker_id, "done": done, "total": total, "message": message}
        resp = self.client.post(f"/api/v1/worker/jobs/{job_id}/progress", json=body)
        return bool(self._json(resp)["cancel_requested"])

    def complete(
        self,
        job_id: str,
        worker_id: str,
        succeeded: bool,
        error: str | None = None,
        result: dict | None = None,
        root_offline: bool = False,
    ) -> dict:
        body = {
            "worker_id": worker_id,
            "succeeded": succeeded,
            "error": error,
            "result": result or {},
            "root_offline": root_offline,
        }
        return self._json(self.client.post(f"/api/v1/worker/jobs/{job_id}/complete", json=body))
