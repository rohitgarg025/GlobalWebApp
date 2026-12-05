"""Runtime settings, read from environment variables (or a .env file)."""
from __future__ import annotations

from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="BBS_", extra="ignore")

    # Claude API. ANTHROPIC_API_KEY is read by the SDK itself (no BBS_ prefix).
    model: str = "claude-opus-5-5"          # reads the drawings (vision + reasoning)
    light_model: str = "claude-haiku-5-5"   # sheet classification fallback, notes parsing
    effort: str = "high"                    # output_config.effort for extraction calls
    max_tokens: int = 32000
    max_concurrency: int = 4                # parallel Claude requests per job
    request_timeout_s: float = 600.0
    mock_llm: bool = False                  # True = no API calls, use fixtures (tests / dry runs)
    mock_dir: Path | None = None            # folder of canned responses for mock mode

    # Rendering
    tile_long_edge_px: int = 2400           # stays under the 2576 px high-res limit
    min_text_px: float = 13.0               # target rendered height of callout text
    max_tiles_per_sheet: int = 24

    # Storage
    # BBS_DIR (as on the server's data volume); jobs live in <data_dir>/jobs/<job_id>/
    data_dir: Path = Field(Path(__file__).resolve().parents[3] / "temp" / "bbs",
                           validation_alias=AliasChoices("BBS_DIR", "BBS_DATA_DIR"))
    max_upload_mb: int = 400
    job_workers: int = 1                    # BBS runs at a time (a 150 MB DXF needs 2-3 GB RAM)


settings = Settings()
