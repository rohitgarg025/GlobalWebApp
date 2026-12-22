"""Voice Assistant settings, read from environment variables (prefix VOICE_)."""
from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # env_ignore_empty: "VOICE_EXTRACTOR=" means the default
    model_config = SettingsConfigDict(env_file=".env", env_prefix="VOICE_", extra="ignore", env_ignore_empty=True)

    # Who reads the tasks out of the transcript:
    #   claude — Claude on the server (needs ANTHROPIC_API_KEY): the most exact. The app then
    #            skips the on-device model in the browser.
    #   rules  — no API: the on-device model in the browser where it can run, else built-in rules
    extractor: str = "rules"

    # Who may create boards, besides admins and any role whose name contains "manager":
    # comma-separated role names and emails (VOICE_BOARD_CREATOR_ROLES, VOICE_BOARD_CREATOR_EMAILS).
    # dev@local is the local dev login, which acts as a manager for now.
    board_creator_roles: str = ""
    board_creator_emails: str = "dev@local"

    # Files attached to tickets: kept on disk here (VOICE_FILES_DIR; on the server, a folder on
    # the data volume), at most this size each (VOICE_MAX_FILE_MB).
    files_dir: Path = Path(__file__).resolve().parents[3] / "temp" / "voice" / "attachments"
    max_file_mb: int = 20

    # Claude, when extractor=claude. ANTHROPIC_API_KEY is read by the SDK itself.
    model: str = "claude-sonnet-5-5"
    effort: str | None = "medium"    # output_config.effort, as in BBS; empty to leave it out
    max_tokens: int = 16000
    request_timeout_s: float = 120.0

    # Words Claude should expect, with how speech recognition tends to mishear them.
    glossary: str = (
        "MPR = monthly progress report (heard as 'empier', 'm p r', 'empire'); "
        "DPR = daily progress report; BBS = bar bending schedule ('b b s'); "
        "GFC = good-for-construction drawings; BOQ = bill of quantities ('b o q'); "
        "RCC = reinforced cement concrete; RMC = ready-mix concrete; NCR = non-conformance report; "
        "RFI = request for information; shuttering / formwork; hindrance register; drawing register; "
        "Global OS = the company's internal app, with modules Drawing Register, Report Transformer, "
        "Quantity Takeoff, Bar Bending Schedule, Hindrance Register, MPR, Contract Extractor"
    )

    # "Today" for resolving "by Friday" / "kal": the team's time zone, not the server's (UTC).
    timezone: str = "Asia/Kolkata"


settings = Settings()
