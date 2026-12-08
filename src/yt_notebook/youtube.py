"""YouTube RSS discovery, handle resolution, and date filtering."""

from __future__ import annotations

import json
import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

import requests

from yt_notebook.config import SourceConfig

logger = logging.getLogger(__name__)

ATOM_NS = "http://www.w3.org/2005/Atom"
YT_NS = "http://www.youtube.com/xml/schemas/2015"
NS = {"atom": ATOM_NS, "yt": YT_NS}

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
    "Cookie": "CONSENT=YES+",
}

CHANNEL_ID_PATTERNS = (
    re.compile(r'<link\s+rel=["\']canonical["\']\s+href=["\']https://www\.youtube\.com/channel/(UC[A-Za-z0-9_-]{22})["\']'),
    re.compile(r'<meta\s+itemprop=["\']identifier["\']\s+content=["\'](UC[A-Za-z0-9_-]{22})["\']'),
    re.compile(r'"externalId"\s*:\s*"(UC[A-Za-z0-9_-]{22})"'),
    re.compile(r'"channelId"\s*:\s*"(UC[A-Za-z0-9_-]{22})"'),
)


@dataclass(frozen=True)
class VideoItem:
    """Represents a YouTube video discovered from RSS."""

    video_id: str
    title: str
    url: str
    published_at: datetime
    source_name: str
    channel_name: str
    is_short: bool


def parse_youtube_source(url: str) -> tuple[str, str]:
    """Parse a YouTube channel or playlist URL into (source_type, identifier)."""
    parsed = urlparse(url.strip())
    host = parsed.netloc.lower()
    if host not in {"www.youtube.com", "youtube.com", "m.youtube.com"}:
        raise ValueError(f"Unsupported YouTube host in URL: {url}")

    path = parsed.path.rstrip("/")
    query = parse_qs(parsed.query)

    if path == "/playlist" or "list" in query:
        list_ids = query.get("list", [])
        if list_ids and list_ids[0].strip():
            return ("playlist", list_ids[0].strip())
        raise ValueError(f"Playlist URL missing 'list' query parameter: {url}")

    channel_match = re.match(r"^/channel/(UC[A-Za-z0-9_-]{22})(?:/.*)?$", path)
    if channel_match:
        return ("channel_id", channel_match.group(1))

    handle_match = re.match(r"^/(@[^/]+)(?:/.*)?$", path)
    if handle_match:
        return ("handle", handle_match.group(1))

    raise ValueError(f"Unsupported YouTube URL format: {url}")


def _load_channel_cache(cache_path: Path) -> dict[str, str]:
    if not cache_path.exists():
        return {}
    try:
        with cache_path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items()}
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Failed to read channel cache %s: %s", cache_path, exc)
    return {}


def _save_channel_cache(cache_path: Path, cache: dict[str, str]) -> None:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    with cache_path.open("w", encoding="utf-8") as fh:
        json.dump(cache, fh, ensure_ascii=False, indent=2)


def resolve_handle_to_channel_id(
    handle: str,
    cache_path: Path,
    session: requests.Session,
    timeout: int = 20,
) -> str:
    """Resolve a YouTube @handle to its UC... channel ID, caching results locally."""
    normalized_handle = handle if handle.startswith("@") else f"@{handle}"
    cache = _load_channel_cache(cache_path)
    if normalized_handle in cache:
        return cache[normalized_handle]

    target_url = f"https://www.youtube.com/{normalized_handle}"
    resp = session.get(target_url, headers=BROWSER_HEADERS, timeout=timeout)
    resp.raise_for_status()

    html = resp.text
    for pattern in CHANNEL_ID_PATTERNS:
        match = pattern.search(html)
        if match:
            channel_id = match.group(1)
            cache[normalized_handle] = channel_id
            _save_channel_cache(cache_path, cache)
            return channel_id

    raise ValueError(f"Could not resolve channel ID for YouTube handle: {normalized_handle}")


def build_rss_url(source_type: str, source_id: str) -> str:
    """Build YouTube Atom RSS URL for a playlist or channel ID."""
    if source_type == "playlist":
        return f"https://www.youtube.com/feeds/videos.xml?playlist_id={source_id}"
    if source_type == "channel_id":
        return f"https://www.youtube.com/feeds/videos.xml?channel_id={source_id}"
    raise ValueError(f"Cannot build RSS URL for source_type '{source_type}'")


def parse_rss_feed(xml_text: str, source_name: str, tz: ZoneInfo) -> list[VideoItem]:
    """Parse YouTube Atom XML into VideoItem objects converted to the target timezone."""
    root = ET.fromstring(xml_text)
    feed_author = root.findtext("atom:author/atom:name", default="", namespaces=NS).strip()

    items: list[VideoItem] = []
    for entry in root.findall("atom:entry", namespaces=NS):
        video_id = entry.findtext("yt:videoId", default="", namespaces=NS).strip()
        title = entry.findtext("atom:title", default="", namespaces=NS).strip()
        published_raw = entry.findtext("atom:published", default="", namespaces=NS).strip()
        if not video_id or not published_raw:
            continue

        entry_author = entry.findtext("atom:author/atom:name", default="", namespaces=NS).strip()
        channel_name = entry_author or feed_author or source_name

        raw_link = ""
        for link_el in entry.findall("atom:link", namespaces=NS):
            if link_el.attrib.get("rel", "alternate") == "alternate":
                raw_link = link_el.attrib.get("href", "")
                break

        published_dt = datetime.fromisoformat(published_raw.replace("Z", "+00:00"))
        if published_dt.tzinfo is None:
            published_dt = published_dt.replace(tzinfo=tz)
        else:
            published_dt = published_dt.astimezone(tz)

        is_short = ("/shorts/" in raw_link.lower()) or ("#shorts" in title.lower())
        canonical_url = f"https://www.youtube.com/watch?v={video_id}"

        items.append(
            VideoItem(
                video_id=video_id,
                title=title or video_id,
                url=canonical_url,
                published_at=published_dt,
                source_name=source_name,
                channel_name=channel_name,
                is_short=is_short,
            )
        )

    return items


def fetch_videos_for_sources(
    sources: list[SourceConfig],
    tz: ZoneInfo,
    cache_path: Path,
    target_date: date | None = None,
    hours: int | None = None,
    exclude_shorts: bool = True,
    session: requests.Session | None = None,
    now: datetime | None = None,
    timeout: int = 20,
) -> tuple[list[VideoItem], list[str]]:
    """Fetch, filter, and deduplicate videos from all configured sources."""
    own_session = session is None
    sess = session or requests.Session()
    current_now = now.astimezone(tz) if now is not None else datetime.now(tz)
    effective_date = target_date or current_now.date()

    collected: list[VideoItem] = []
    seen_ids: set[str] = set()
    errors: list[str] = []

    try:
        for src in sources:
            try:
                source_type, source_id = parse_youtube_source(src.url)
                if source_type == "handle":
                    source_id = resolve_handle_to_channel_id(source_id, cache_path, sess, timeout=timeout)
                    source_type = "channel_id"

                rss_url = build_rss_url(source_type, source_id)
                resp = sess.get(rss_url, headers=BROWSER_HEADERS, timeout=timeout)
                resp.raise_for_status()
                feed_items = parse_rss_feed(resp.text, src.name, tz)

                if len(feed_items) >= 15:
                    matching_in_feed = [
                        item
                        for item in feed_items
                        if _matches_window(item, effective_date, hours, current_now)
                    ]
                    if len(matching_in_feed) == len(feed_items):
                        logger.warning(
                            "Source '%s' returned 15 RSS entries and all match the filter; "
                            "YouTube RSS caps feeds at 15 items so older items from today may be truncated.",
                            src.name,
                        )

                for item in feed_items:
                    if exclude_shorts and item.is_short:
                        continue
                    if not _matches_window(item, effective_date, hours, current_now):
                        continue
                    if item.video_id in seen_ids:
                        continue
                    seen_ids.add(item.video_id)
                    collected.append(item)
            except Exception as exc:  # noqa: BLE001 - isolate per-source errors
                msg = f"Source '{src.name}' ({src.url}) failed: {exc}"
                logger.error(msg)
                errors.append(msg)
    finally:
        if own_session:
            sess.close()

    collected.sort(key=lambda v: v.published_at)
    return collected, errors


def _matches_window(
    item: VideoItem,
    target_date: date,
    hours: int | None,
    now: datetime,
) -> bool:
    if hours is not None:
        cutoff = now - timedelta(hours=hours)
        return cutoff <= item.published_at <= now
    return item.published_at.date() == target_date
