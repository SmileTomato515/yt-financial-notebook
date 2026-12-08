"""Local JSON state tracking to ensure idempotent daily imports."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def load_state(state_path: Path) -> dict[str, Any]:
    """Load persisted daily import state from JSON."""
    if not state_path.exists():
        return {"days": {}}
    try:
        with state_path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and isinstance(data.get("days"), dict):
            return data
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Failed to read state file %s: %s", state_path, exc)
    return {"days": {}}


def save_state(state_path: Path, state: dict[str, Any]) -> None:
    """Persist daily import state to JSON."""
    state_path.parent.mkdir(parents=True, exist_ok=True)
    with state_path.open("w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=2)


def get_imported_video_ids(state: dict[str, Any], date_str: str) -> set[str]:
    """Return the set of video IDs already recorded for date_str."""
    day_entry = state.get("days", {}).get(date_str, {})
    ids = day_entry.get("video_ids", [])
    return {str(v) for v in ids}


def record_imported_videos(
    state: dict[str, Any],
    date_str: str,
    notebook_name: str,
    video_ids: list[str],
) -> None:
    """Record newly imported video IDs for date_str."""
    days = state.setdefault("days", {})
    day_entry = days.setdefault(date_str, {"notebook_name": notebook_name, "video_ids": []})
    day_entry["notebook_name"] = notebook_name
    existing = {str(v) for v in day_entry.get("video_ids", [])}
    for vid in video_ids:
        if vid not in existing:
            day_entry["video_ids"].append(vid)
            existing.add(vid)
