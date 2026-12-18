import socket
from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class WorkerSettings(BaseSettings):
    """Worker configuration (FOTOMIND_* variables, or .env on the Windows PC)."""

    model_config = SettingsConfigDict(
        env_prefix="FOTOMIND_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Production: the portal URL. Local development: http://localhost:8000.
    api_url: str = "http://localhost:8000"
    # Portal (Caddy basic auth) credentials; Caddy turns them into Remote-User for the API.
    api_user: str | None = None
    api_password: SecretStr | None = None
    # Must match WORKER_TOKEN on the API (Jenkins credential fotomind-worker-token in prod).
    worker_token: SecretStr | None = None
    request_timeout_s: float = 30.0

    # Name of this machine in storage_root.host / job.host; roots are scanned only here.
    worker_host: str = Field(default_factory=socket.gethostname)
    thumbnail_px: int = Field(default=512, ge=128, le=1024)
    preview_px: int = Field(default=1600, ge=512, le=4096)
    batch_size: int = Field(default=50, ge=1, le=500)
    poll_interval_s: float = 10.0

    # Working files on the PC's NVMe (PRD 7.1). Originals are never written.
    cache_dir: Path = Path("./.data/worker-cache")
    semantic_model_id: str = "onnx-community/siglip2-base-patch16-224-ONNX"
    # Local Ollama (or OpenAI-compatible Vision API) for AI auto-captioning (ADR-0005).
    caption_api_url: str = "http://127.0.0.1:11434/v1"
    caption_api_key: SecretStr | None = None
    caption_model: str = "qwen2.5vl:3b"

    # Develop (EPIC 6). Exports are written here, never next to the originals (ADR-0007).
    export_dir: Path = Field(default_factory=lambda: Path.home() / "Pictures" / "FotoMind Exports")
    # rawtherapee-cli.exe for the RawTherapee engine (otherwise found on PATH/Program Files).
    rawtherapee_cli: str | None = None
    # `run` long-polls the API this long per claim, so previews start almost immediately.
    claim_wait_s: float = Field(default=20.0, ge=0, le=25)

    @field_validator(
        "api_password", "worker_token", "caption_api_key", "rawtherapee_cli", mode="before"
    )
    @classmethod
    def _blank_is_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value


@lru_cache
def get_worker_settings() -> WorkerSettings:
    return WorkerSettings()
