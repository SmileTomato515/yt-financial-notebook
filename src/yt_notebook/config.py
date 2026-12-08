"""Configuration loading and validation."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from dotenv import load_dotenv


@dataclass(frozen=True)
class SourceConfig:
    """A configured YouTube channel or playlist source."""

    name: str
    url: str


@dataclass(frozen=True)
class AppConfig:
    """Application settings loaded from config.yaml and .env."""

    timezone: ZoneInfo
    timezone_name: str
    target_date_offset_days: int
    notebook_title_template: str
    exclude_shorts: bool
    skip_if_no_videos: bool
    wait_for_processing: bool
    poll_timeout_seconds: int
    poll_interval_seconds: int
    max_title_length: int
    sources: list[SourceConfig]
    gcp_project_id: str
    auth_mode: str
    oauth_client_secrets_file: Path
    oauth_token_file: Path
    base_dir: Path


def _resolve_path(base_dir: Path, raw_path: str) -> Path:
    path = Path(raw_path)
    if path.is_absolute():
        return path
    return (base_dir / path).resolve()


def load_config(config_path: Path, env_path: Path | None = None) -> AppConfig:
    """Load YAML configuration and environment variables."""
    resolved_config = config_path.resolve()
    if not resolved_config.exists():
        raise FileNotFoundError(f"Config file not found: {resolved_config}")

    base_dir = resolved_config.parent
    dotenv_target = env_path if env_path is not None else (base_dir / ".env")
    if dotenv_target.exists():
        load_dotenv(dotenv_target, override=False)

    with resolved_config.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}

    if not isinstance(raw, dict):
        raise ValueError("config.yaml root must be a mapping")

    tz_name = str(raw.get("timezone", "Asia/Taipei")).strip()
    try:
        tz = ZoneInfo(tz_name)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"Invalid timezone '{tz_name}': {exc}") from exc

    raw_sources = raw.get("sources")
    if not isinstance(raw_sources, list) or not raw_sources:
        raise ValueError("config.yaml must define a non-empty 'sources' list")

    sources: list[SourceConfig] = []
    for idx, item in enumerate(raw_sources):
        if not isinstance(item, dict):
            raise ValueError(f"sources[{idx}] must be a mapping with 'name' and 'url'")
        name = str(item.get("name", "")).strip()
        url = str(item.get("url", "")).strip()
        if not name or not url:
            raise ValueError(f"sources[{idx}] requires non-empty 'name' and 'url'")
        sources.append(SourceConfig(name=name, url=url))

    auth_mode = os.getenv("AUTH_MODE", "oauth").strip().lower() or "oauth"
    if auth_mode not in {"oauth", "adc"}:
        raise ValueError(f"Unsupported AUTH_MODE '{auth_mode}'. Expected 'oauth' or 'adc'.")

    client_secrets_raw = os.getenv("OAUTH_CLIENT_SECRETS_FILE", "credentials/client_secret.json").strip()
    token_file_raw = os.getenv("OAUTH_TOKEN_FILE", "credentials/token.json").strip()

    return AppConfig(
        timezone=tz,
        timezone_name=tz_name,
        target_date_offset_days=int(raw.get("target_date_offset_days", 0)),
        notebook_title_template=str(raw.get("notebook_title_template", "{date} 財經與選股重點")),
        exclude_shorts=bool(raw.get("exclude_shorts", True)),
        skip_if_no_videos=bool(raw.get("skip_if_no_videos", True)),
        wait_for_processing=bool(raw.get("wait_for_processing", True)),
        poll_timeout_seconds=int(raw.get("poll_timeout_seconds", 180)),
        poll_interval_seconds=int(raw.get("poll_interval_seconds", 5)),
        max_title_length=int(raw.get("max_title_length", 120)),
        sources=sources,
        gcp_project_id=os.getenv("GCP_PROJECT_ID", "").strip(),
        auth_mode=auth_mode,
        oauth_client_secrets_file=_resolve_path(base_dir, client_secrets_raw),
        oauth_token_file=_resolve_path(base_dir, token_file_raw),
        base_dir=base_dir,
    )
