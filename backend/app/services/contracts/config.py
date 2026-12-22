"""Runtime settings for the contract extractor, read from environment variables (or a .env file)."""
from __future__ import annotations

from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="CONTRACTS_", extra="ignore")

    # Claude engine. ANTHROPIC_API_KEY is read by the SDK itself (no CONTRACTS_ prefix), the same key BBS uses.
    model: str = "claude-sonnet-5-5"
    max_tokens: int = 16000
    max_pages_per_request: int = 100      # longer PDFs are split and the answers merged
    inline_limit_mb: float = 20           # bigger PDFs go through the Files API (deleted after the run)
    request_timeout_s: float = 900.0

    # Private engine: the RAG service on our own GPU server (e.g. http://10.0.1.25:8000). Empty = off.
    rag_url: str = ""
    rag_timeout_s: int = 1800

    # Local storage, used when S3_BUCKET is not set: <data_dir>/jobs/<job_id>/ (input file, results, Excel files)
    data_dir: Path = Field(Path(__file__).resolve().parents[3] / "temp" / "contracts",
                           validation_alias=AliasChoices("CONTRACTS_DIR", "CONTRACTS_DATA_DIR"))
    max_upload_mb: int = 150
    job_workers: int = 2


settings = Settings()

EXTENSIONS = {".pdf", ".docx", ".jpg", ".jpeg", ".png", ".heic", ".heif"}
