"""Unit tests for GeminiNotebookClient."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from yt_notebook.notebook_api import GeminiNotebookClient


def _make_response(status_code: int, json_data: dict | None = None, text: str = "") -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.text = text if text else ("{}" if json_data is not None else "")
    if json_data is not None:
        resp.json.return_value = json_data
        if not text:
            resp.text = "json"
    return resp


def test_headers_and_find_or_create_notebook_reuses_existing() -> None:
    session = MagicMock()
    session.request.side_effect = [
        _make_response(
            200,
            {
                "notebooks": [{"name": "notebooks/old", "displayName": "2026-12-05 財經與選股重點"}],
                "nextPageToken": "p2",
            },
        ),
        _make_response(
            200,
            {
                "notebooks": [{"name": "notebooks/today", "displayName": "2026-12-06 財經與選股重點"}],
            },
        ),
    ]

    client = GeminiNotebookClient(project_id="my-proj", access_token="tok-123", session=session)
    nb, created = client.find_or_create_notebook("2026-12-06 財經與選股重點")

    assert created is False
    assert nb["name"] == "notebooks/today"
    assert session.request.call_count == 2

    first_call_headers = session.request.call_args_list[0].kwargs["headers"]
    assert first_call_headers["Authorization"] == "Bearer tok-123"
    assert first_call_headers["x-goog-user-project"] == "my-proj"


def test_find_or_create_notebook_creates_when_absent() -> None:
    session = MagicMock()
    session.request.side_effect = [
        _make_response(200, {"notebooks": []}),
        _make_response(200, {"name": "notebooks/new-id", "displayName": "2026-12-06 財經與選股重點"}),
    ]

    client = GeminiNotebookClient(project_id="my-proj", access_token="tok-123", session=session)
    nb, created = client.find_or_create_notebook("2026-12-06 財經與選股重點")

    assert created is True
    assert nb["name"] == "notebooks/new-id"
    post_call = session.request.call_args_list[1]
    assert post_call.kwargs["method"] == "POST"
    assert post_call.kwargs["json"] == {"displayName": "2026-12-06 財經與選股重點"}


def test_add_youtube_source_payload_and_retry_on_429() -> None:
    session = MagicMock()
    session.request.side_effect = [
        _make_response(429, text="rate limited"),
        _make_response(200, {"name": "notebooks/n1/sources/s1", "state": "PROCESSING"}),
    ]

    client = GeminiNotebookClient(project_id="my-proj", access_token="tok-123", session=session)
    with patch("yt_notebook.notebook_api.time.sleep", return_value=None):
        src = client.add_youtube_source(
            notebook_name="notebooks/n1",
            display_name="[範例財經頻道] 台股大解析",
            video_url="https://www.youtube.com/watch?v=abc123",
        )

    assert src["name"] == "notebooks/n1/sources/s1"
    assert session.request.call_count == 2
    sent_json = session.request.call_args_list[1].kwargs["json"]
    assert sent_json == {
        "displayName": "[範例財經頻道] 台股大解析",
        "webContent": {"url": "https://www.youtube.com/watch?v=abc123"},
    }


def test_wait_for_sources_polls_until_terminal_states() -> None:
    session = MagicMock()
    session.request.side_effect = [
        _make_response(200, {"name": "notebooks/n1/sources/s1", "state": "PROCESSING"}),
        _make_response(200, {"name": "notebooks/n1/sources/s2", "state": "ACTIVE"}),
        _make_response(200, {"name": "notebooks/n1/sources/s1", "state": "FAILED", "error": {"message": "No captions"}}),
    ]

    client = GeminiNotebookClient(project_id="my-proj", access_token="tok-123", session=session)
    with patch("yt_notebook.notebook_api.time.sleep", return_value=None):
        statuses = client.wait_for_sources(
            ["notebooks/n1/sources/s1", "notebooks/n1/sources/s2"],
            timeout_seconds=30,
            poll_interval=1,
        )

    assert statuses["notebooks/n1/sources/s1"]["state"] == "FAILED"
    assert statuses["notebooks/n1/sources/s2"]["state"] == "ACTIVE"
    assert GeminiNotebookClient.notebook_web_url({"name": "notebooks/abc-123"}) == (
        "https://notebooklm.google.com/notebook/abc-123"
    )
