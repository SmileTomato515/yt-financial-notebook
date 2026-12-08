"""Unit tests for YouTube RSS discovery, handle resolution, and filtering."""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest

from yt_notebook.config import SourceConfig
from yt_notebook.youtube import (
    build_rss_url,
    fetch_videos_for_sources,
    parse_rss_feed,
    parse_youtube_source,
    resolve_handle_to_channel_id,
)

TAIPEI_TZ = ZoneInfo("Asia/Taipei")

SAMPLE_ATOM_XML = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015"
      xmlns="http://www.w3.org/2005/Atom">
  <title>Test Financial Channel</title>
  <author><name>Test Channel</name></author>
  <entry>
    <yt:videoId>vid_taipei_today</yt:videoId>
    <title>台股選股重點 12/06</title>
    <link rel="alternate" href="https://www.youtube.com/watch?v=vid_taipei_today"/>
    <author><name>Test Channel</name></author>
    <published>2026-12-06T15:30:00+00:00</published>
  </entry>
  <entry>
    <yt:videoId>vid_taipei_next_day</yt:videoId>
    <title>明日盤前分析</title>
    <link rel="alternate" href="https://www.youtube.com/watch?v=vid_taipei_next_day"/>
    <author><name>Test Channel</name></author>
    <published>2026-12-06T16:30:00+00:00</published>
  </entry>
  <entry>
    <yt:videoId>vid_short_1</yt:videoId>
    <title>盤中快訊 #shorts</title>
    <link rel="alternate" href="https://www.youtube.com/shorts/vid_short_1"/>
    <author><name>Test Channel</name></author>
    <published>2026-12-06T10:00:00+00:00</published>
  </entry>
</feed>
"""


def test_parse_youtube_source_formats() -> None:
    assert parse_youtube_source("https://www.youtube.com/@example_channel") == ("handle", "@example_channel")
    assert parse_youtube_source("https://www.youtube.com/channel/UC1234567890123456789012") == (
        "channel_id",
        "UC1234567890123456789012",
    )
    assert parse_youtube_source(
        "https://www.youtube.com/playlist?list=PL_EXAMPLE_PLAYLIST_ID"
    ) == ("playlist", "PL_EXAMPLE_PLAYLIST_ID")

    with pytest.raises(ValueError):
        parse_youtube_source("https://example.com/@someone")


def test_build_rss_url() -> None:
    assert (
        build_rss_url("playlist", "PL123")
        == "https://www.youtube.com/feeds/videos.xml?playlist_id=PL123"
    )
    assert (
        build_rss_url("channel_id", "UC123")
        == "https://www.youtube.com/feeds/videos.xml?channel_id=UC123"
    )


def test_resolve_handle_to_channel_id_uses_cache_and_html(tmp_path: Path) -> None:
    cache_path = tmp_path / "channel_cache.json"
    session = MagicMock()
    resp = MagicMock()
    resp.text = '<link rel="canonical" href="https://www.youtube.com/channel/UCabcdefghijklmnopqrstuv">'
    resp.raise_for_status.return_value = None
    session.get.return_value = resp

    cid = resolve_handle_to_channel_id("@example_channel", cache_path, session)
    assert cid == "UCabcdefghijklmnopqrstuv"
    assert session.get.call_count == 1
    assert json.loads(cache_path.read_text(encoding="utf-8")) == {
        "@example_channel": "UCabcdefghijklmnopqrstuv"
    }

    # Second call should hit cache and not invoke session.get again
    cid2 = resolve_handle_to_channel_id("@example_channel", cache_path, session)
    assert cid2 == "UCabcdefghijklmnopqrstuv"
    assert session.get.call_count == 1


def test_parse_rss_feed_timezone_and_shorts() -> None:
    items = parse_rss_feed(SAMPLE_ATOM_XML, "範例財經頻道", TAIPEI_TZ)
    assert len(items) == 3

    first = items[0]
    assert first.video_id == "vid_taipei_today"
    assert first.url == "https://www.youtube.com/watch?v=vid_taipei_today"
    assert first.published_at.date() == date(2026, 12, 6)
    assert first.published_at.hour == 23
    assert first.is_short is False

    second = items[1]
    assert second.published_at.date() == date(2026, 12, 7)
    assert second.published_at.hour == 0

    short_item = items[2]
    assert short_item.is_short is True
    assert short_item.url == "https://www.youtube.com/watch?v=vid_short_1"


def test_fetch_videos_dedup_and_date_filter(tmp_path: Path) -> None:
    cache_path = tmp_path / "channel_cache.json"
    cache_path.write_text(
        json.dumps({"@example_channel": "UC1111111111111111111111"}),
        encoding="utf-8",
    )

    rss_playlist = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns:yt="http://www.youtube.com/xml/schemas/2015"
          xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <yt:videoId>vid_taipei_today</yt:videoId>
        <title>重複影片</title>
        <link rel="alternate" href="https://www.youtube.com/watch?v=vid_taipei_today"/>
        <published>2026-12-06T15:30:00+00:00</published>
      </entry>
      <entry>
        <yt:videoId>vid_playlist_only</yt:videoId>
        <title>範例播放清單第一段</title>
        <link rel="alternate" href="https://www.youtube.com/watch?v=vid_playlist_only"/>
        <published>2026-12-06T13:00:00+00:00</published>
      </entry>
    </feed>
    """

    def fake_get(url: str, **kwargs):
        resp = MagicMock()
        resp.raise_for_status.return_value = None
        if "channel_id=UC1111111111111111111111" in url:
            resp.text = SAMPLE_ATOM_XML
        elif "playlist_id=PL_TEST" in url:
            resp.text = rss_playlist
        else:
            raise AssertionError(f"Unexpected URL: {url}")
        return resp

    session = MagicMock()
    session.get.side_effect = fake_get

    sources = [
        SourceConfig(name="範例財經頻道", url="https://www.youtube.com/@example_channel"),
        SourceConfig(name="範例播放清單", url="https://www.youtube.com/playlist?list=PL_TEST"),
    ]

    videos, errors = fetch_videos_for_sources(
        sources=sources,
        tz=TAIPEI_TZ,
        cache_path=cache_path,
        target_date=date(2026, 12, 6),
        exclude_shorts=True,
        session=session,
        now=datetime(2026, 12, 6, 23, 0, tzinfo=TAIPEI_TZ),
    )

    assert errors == []
    assert [v.video_id for v in videos] == ["vid_playlist_only", "vid_taipei_today"]
