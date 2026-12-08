"""Unit tests for the CLI workflow in yt_notebook.main."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

from yt_notebook.main import format_source_display_name, run
from yt_notebook.youtube import VideoItem

TAIPEI_TZ = ZoneInfo("Asia/Taipei")


def _write_test_config(tmp_path: Path, offset_days: int = 0) -> Path:
    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        f"""timezone: "Asia/Taipei"
target_date_offset_days: {offset_days}
notebook_title_template: "{{date}} 財經與選股重點"
exclude_shorts: true
skip_if_no_videos: true
wait_for_processing: true
poll_timeout_seconds: 10
poll_interval_seconds: 1
max_title_length: 40
sources:
  - name: "範例財經頻道"
    url: "https://www.youtube.com/@example_channel"
""",
        encoding="utf-8",
    )
    return cfg


def _sample_video(vid: str = "vid1", title: str = "台股盤後焦點") -> VideoItem:
    return VideoItem(
        video_id=vid,
        title=title,
        url=f"https://www.youtube.com/watch?v={vid}",
        published_at=datetime(2026, 12, 6, 20, 0, tzinfo=TAIPEI_TZ),
        source_name="範例財經頻道",
        channel_name="範例財經頻道",
        is_short=False,
    )


def test_format_source_display_name_truncates() -> None:
    video = _sample_video(title="這是一個非常長的財經節目標題用來測試截斷功能是否正常運作")
    formatted = format_source_display_name(video, max_length=20)
    assert len(formatted) <= 20
    assert formatted.endswith("...")


def test_dry_run_requires_no_gcp_credentials(tmp_path: Path, monkeypatch) -> None:
    cfg = _write_test_config(tmp_path)
    monkeypatch.delenv("GCP_PROJECT_ID", raising=False)

    with patch("yt_notebook.main.fetch_videos_for_sources", return_value=([_sample_video()], [])):
        exit_code = run(["--config", str(cfg), "--date", "2026-12-06", "--dry-run"])

    assert exit_code == 0


def test_zero_videos_skips_notebook_creation(tmp_path: Path, monkeypatch) -> None:
    cfg = _write_test_config(tmp_path)
    monkeypatch.setenv("GCP_PROJECT_ID", "demo-project")
    factory = MagicMock()

    with patch("yt_notebook.main.fetch_videos_for_sources", return_value=([], [])):
        exit_code = run(["--config", str(cfg), "--date", "2026-12-06"], client_factory=factory)

    assert exit_code == 0
    factory.assert_not_called()


def test_idempotent_rerun_and_partial_failure(tmp_path: Path, monkeypatch) -> None:
    cfg = _write_test_config(tmp_path)
    monkeypatch.setenv("GCP_PROJECT_ID", "demo-project")

    v1 = _sample_video("vid1", "第一支影片")
    v2 = _sample_video("vid2", "第二支影片")

    client = MagicMock()
    client.find_or_create_notebook.return_value = ({"name": "notebooks/nb1"}, True)
    client.list_sources.return_value = []
    client.notebook_web_url.return_value = "https://notebooklm.google.com/notebook/nb1"

    def add_side_effect(notebook_name: str, display_name: str, video_url: str):
        if "vid1" in video_url:
            return {"name": "notebooks/nb1/sources/s1", "state": "PROCESSING"}
        raise RuntimeError("transient video failure")

    client.add_youtube_source.side_effect = add_side_effect
    client.wait_for_sources.return_value = {
        "notebooks/nb1/sources/s1": {"name": "notebooks/nb1/sources/s1", "state": "ACTIVE"}
    }

    with (
        patch("yt_notebook.main.fetch_videos_for_sources", return_value=([v1, v2], [])),
        patch("yt_notebook.main.get_access_token", return_value="fake-token"),
    ):
        exit_code_1 = run(
            ["--config", str(cfg), "--date", "2026-12-06"],
            client_factory=lambda **_: client,
        )

    assert exit_code_1 == 0
    assert client.add_youtube_source.call_count == 2

    # Second run: vid1 is recorded in state.json so only vid2 is attempted
    client.add_youtube_source.reset_mock()
    client.add_youtube_source.side_effect = None
    client.add_youtube_source.return_value = {"name": "notebooks/nb1/sources/s2", "state": "PROCESSING"}
    client.wait_for_sources.return_value = {
        "notebooks/nb1/sources/s2": {"name": "notebooks/nb1/sources/s2", "state": "ACTIVE"}
    }

    with (
        patch("yt_notebook.main.fetch_videos_for_sources", return_value=([v1, v2], [])),
        patch("yt_notebook.main.get_access_token", return_value="fake-token"),
    ):
        exit_code_2 = run(
            ["--config", str(cfg), "--date", "2026-12-06"],
            client_factory=lambda **_: client,
        )

    assert exit_code_2 == 0
    assert client.add_youtube_source.call_count == 1
    assert client.add_youtube_source.call_args.kwargs["video_url"] == "https://www.youtube.com/watch?v=vid2"


def test_target_date_offset_days_and_overrides(tmp_path: Path, monkeypatch) -> None:
    cfg = _write_test_config(tmp_path, offset_days=-1)
    monkeypatch.setenv("GCP_PROJECT_ID", "demo-project")

    captured_dates: list[date] = []

    def fake_fetch(**kwargs):
        captured_dates.append(kwargs["target_date"])
        return ([_sample_video()], [])

    class FakeDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 8, 0, 5, tzinfo=tz)

    client = MagicMock()
    client.find_or_create_notebook.return_value = ({"name": "notebooks/nb1"}, True)
    client.list_sources.return_value = []
    client.add_youtube_source.return_value = {"name": "notebooks/nb1/sources/s1", "state": "ACTIVE"}
    client.wait_for_sources.return_value = {
        "notebooks/nb1/sources/s1": {"name": "notebooks/nb1/sources/s1", "state": "ACTIVE"}
    }
    client.notebook_web_url.return_value = "https://notebooklm.google.com/notebook/nb1"

    with (
        patch("yt_notebook.main.datetime", FakeDateTime),
        patch("yt_notebook.main.fetch_videos_for_sources", side_effect=fake_fetch),
        patch("yt_notebook.main.get_access_token", return_value="fake-token"),
    ):
        # 1. Uses config target_date_offset_days: -1 -> yesterday (2026-12-07)
        assert run(["--config", str(cfg)], client_factory=lambda **_: client) == 0
        assert captured_dates[-1] == date(2026, 12, 7)
        assert client.find_or_create_notebook.call_args[0][0] == "2026-12-07 財經與選股重點"

        # 2. --offset-days 0 overrides config -1 -> today (2026-12-08)
        assert run(["--config", str(cfg), "--offset-days", "0"], client_factory=lambda **_: client) == 0
        assert captured_dates[-1] == date(2026, 12, 8)
        assert client.find_or_create_notebook.call_args[0][0] == "2026-12-08 財經與選股重點"

        # 3. --date overrides both config and --offset-days
        assert (
            run(
                ["--config", str(cfg), "--offset-days", "0", "--date", "2026-12-05"],
                client_factory=lambda **_: client,
            )
            == 0
        )
        assert captured_dates[-1] == date(2026, 12, 5)
        assert client.find_or_create_notebook.call_args[0][0] == "2026-12-05 財經與選股重點"
