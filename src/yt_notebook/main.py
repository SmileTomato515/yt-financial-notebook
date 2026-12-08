"""CLI entry point for daily YouTube-to-Gemini-Notebook ingestion."""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Sequence

from yt_notebook.auth import get_access_token
from yt_notebook.config import AppConfig, load_config
from yt_notebook.notebook_api import GeminiNotebookClient
from yt_notebook.state import (
    get_imported_video_ids,
    load_state,
    record_imported_videos,
    save_state,
)
from yt_notebook.youtube import VideoItem, fetch_videos_for_sources

logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser."""
    parser = argparse.ArgumentParser(
        description="Fetch today's financial YouTube videos and import them into a Gemini Notebook."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("config.yaml"),
        help="Path to config.yaml (default: config.yaml)",
    )
    parser.add_argument(
        "--date",
        type=str,
        default=None,
        help="Target date in YYYY-MM-DD format (overrides target_date_offset_days and --offset-days)",
    )
    parser.add_argument(
        "--offset-days",
        type=int,
        default=None,
        help="Days offset from today in configured timezone when --date is not set (overrides config target_date_offset_days, e.g. -1 for yesterday, 0 for today)",
    )
    parser.add_argument(
        "--hours",
        type=int,
        default=None,
        help="Optional rolling window in hours instead of calendar date filter",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch and display matching videos without calling Gemini Notebook API",
    )
    parser.add_argument(
        "--auth-only",
        action="store_true",
        help="Run interactive OAuth login to save credentials/token.json and exit",
    )
    parser.add_argument(
        "--no-wait",
        action="store_true",
        help="Do not poll Gemini Notebook API for source processing completion",
    )
    return parser


def _configure_logging() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    if hasattr(sys.stderr, "reconfigure"):
        try:
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def format_source_display_name(video: VideoItem, max_length: int) -> str:
    """Format and truncate a source displayName."""
    full = f"[{video.source_name}] {video.title}"
    if max_length <= 0 or len(full) <= max_length:
        return full
    if max_length <= 3:
        return full[:max_length]
    return full[: max_length - 3].rstrip() + "..."


def _print_video_table(videos: list[VideoItem], target_label: str) -> None:
    print(f"\n=== Discovered Videos ({target_label}) | Total: {len(videos)} ===")
    if not videos:
        print("(No matching videos found)")
        return
    for idx, v in enumerate(videos, start=1):
        ts = v.published_at.strftime("%Y-%m-%d %H:%M")
        print(f"{idx:>2}. [{v.source_name}] {ts} | {v.title}\n    {v.url}")


def _extract_existing_urls_and_names(existing_sources: list[dict]) -> tuple[set[str], set[str]]:
    urls: set[str] = set()
    names: set[str] = set()
    for src in existing_sources:
        disp = src.get("displayName")
        if isinstance(disp, str) and disp.strip():
            names.add(disp.strip())
        web = src.get("webContent")
        if isinstance(web, dict):
            url = web.get("url")
            if isinstance(url, str) and url.strip():
                urls.add(url.strip())
    return urls, names


def _resolve_target_date(
    args_date: str | None,
    args_offset_days: int | None,
    config_offset_days: int,
    now_dt: datetime,
) -> date:
    if args_date:
        return date.fromisoformat(args_date)
    offset = args_offset_days if args_offset_days is not None else config_offset_days
    return now_dt.date() + timedelta(days=offset)


def run(
    argv: Sequence[str] | None = None,
    *,
    client_factory=GeminiNotebookClient,
) -> int:
    """Execute the daily YouTube-to-Gemini-Notebook workflow."""
    args = build_parser().parse_args(argv)
    config: AppConfig = load_config(args.config)

    if args.auth_only:
        get_access_token(
            auth_mode=config.auth_mode,
            client_secrets_file=config.oauth_client_secrets_file,
            token_file=config.oauth_token_file,
            interactive=True,
        )
        logger.info("Authentication succeeded. Token saved to %s", config.oauth_token_file)
        return 0

    now_dt = datetime.now(config.timezone)
    target_date = _resolve_target_date(
        args_date=args.date,
        args_offset_days=args.offset_days,
        config_offset_days=config.target_date_offset_days,
        now_dt=now_dt,
    )

    date_str = target_date.isoformat()
    logger.info("Target date: %s", date_str)
    notebook_title = config.notebook_title_template.format(date=date_str)
    cache_path = config.base_dir / "data" / "channel_cache.json"
    state_path = config.base_dir / "data" / "state.json"

    videos, source_errors = fetch_videos_for_sources(
        sources=config.sources,
        tz=config.timezone,
        cache_path=cache_path,
        target_date=target_date,
        hours=args.hours,
        exclude_shorts=config.exclude_shorts,
    )

    window_label = f"last {args.hours}h" if args.hours is not None else date_str
    _print_video_table(videos, window_label)

    if source_errors:
        logger.warning("%d source(s) encountered errors during fetch.", len(source_errors))

    if not videos and config.skip_if_no_videos:
        logger.info("No videos found for %s and skip_if_no_videos=true. Exiting without creating notebook.", window_label)
        return 0

    if args.dry_run:
        print(f"\n[DRY RUN] Target notebook: {notebook_title}")
        print(f"[DRY RUN] Would add {len(videos)} video(s). No API calls were made.")
        return 0

    if not config.gcp_project_id:
        logger.error("GCP_PROJECT_ID is not set. Configure it in .env before running without --dry-run.")
        return 1

    access_token = get_access_token(
        auth_mode=config.auth_mode,
        client_secrets_file=config.oauth_client_secrets_file,
        token_file=config.oauth_token_file,
        interactive=False,
    )

    client = client_factory(project_id=config.gcp_project_id, access_token=access_token)
    notebook, created = client.find_or_create_notebook(notebook_title)
    notebook_name = notebook["name"]
    action_label = "Created" if created else "Reusing existing"
    logger.info("%s notebook '%s' (%s)", action_label, notebook_title, notebook_name)

    state = load_state(state_path)
    recorded_ids = get_imported_video_ids(state, date_str)
    existing_sources = client.list_sources(notebook_name)
    existing_urls, existing_names = _extract_existing_urls_and_names(existing_sources)

    to_add: list[tuple[VideoItem, str]] = []
    for video in videos:
        display_name = format_source_display_name(video, config.max_title_length)
        if (
            video.video_id in recorded_ids
            or video.url in existing_urls
            or display_name in existing_names
        ):
            logger.info("Skipping already imported video: %s (%s)", video.video_id, video.title)
            continue
        to_add.append((video, display_name))

    if not to_add:
        logger.info("All %d video(s) are already in the notebook.", len(videos))
        print(f"\nNotebook URL: {client.notebook_web_url(notebook)}")
        return 0

    submitted_sources: list[tuple[VideoItem, str]] = []
    added_video_ids: list[str] = []
    add_failures: list[tuple[VideoItem, Exception]] = []

    for video, display_name in to_add:
        try:
            resp = client.add_youtube_source(
                notebook_name=notebook_name,
                display_name=display_name,
                video_url=video.url,
            )
            src_name = resp.get("name", "")
            if src_name:
                submitted_sources.append((video, src_name))
            added_video_ids.append(video.video_id)
            logger.info("Added source: %s -> %s", display_name, src_name or "(submitted)")
        except Exception as exc:  # noqa: BLE001
            logger.error("Failed to add source '%s' (%s): %s", display_name, video.url, exc)
            add_failures.append((video, exc))

    if added_video_ids:
        record_imported_videos(state, date_str, notebook_name, added_video_ids)
        save_state(state_path, state)

    if config.wait_for_processing and not args.no_wait and submitted_sources:
        logger.info("Waiting for %d source(s) to finish processing...", len(submitted_sources))
        statuses = client.wait_for_sources(
            [src_name for _, src_name in submitted_sources],
            timeout_seconds=config.poll_timeout_seconds,
            poll_interval=config.poll_interval_seconds,
        )
        print("\n=== Source Processing Status ===")
        for video, src_name in submitted_sources:
            info = statuses.get(src_name, {})
            st = info.get("state", "UNKNOWN")
            err = info.get("error")
            if err:
                print(f"- [{st}] {video.title} -> {err}")
            else:
                print(f"- [{st}] {video.title}")

    print(f"\nNotebook URL: {client.notebook_web_url(notebook)}")

    if add_failures and not added_video_ids:
        logger.error("All %d source additions failed.", len(add_failures))
        return 1

    return 0


def main() -> int:
    """Console entry point."""
    _configure_logging()
    try:
        return run()
    except Exception as exc:  # noqa: BLE001
        logger.error("Fatal error: %s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
