"""REST client for Google Gemini Notebook API (notebook.googleapis.com/v1)."""

from __future__ import annotations

import logging
import time
from typing import Any

import requests

logger = logging.getLogger(__name__)


class NotebookAPIError(RuntimeError):
    """Raised when the Gemini Notebook API returns an unrecoverable error."""

    def __init__(self, status_code: int, message: str, body: str = "") -> None:
        super().__init__(message)
        self.status_code = status_code
        self.body = body


class GeminiNotebookClient:
    """Thin client around https://notebook.googleapis.com/v1."""

    def __init__(
        self,
        project_id: str,
        access_token: str,
        session: requests.Session | None = None,
        base_url: str = "https://notebook.googleapis.com/v1",
        timeout: int = 30,
    ) -> None:
        if not project_id:
            raise ValueError("project_id is required")
        if not access_token:
            raise ValueError("access_token is required")
        self.project_id = project_id
        self.access_token = access_token
        self.session = session or requests.Session()
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.access_token}",
            "x-goog-user-project": self.project_id,
            "Content-Type": "application/json",
        }

    def _request(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        max_retries: int = 3,
    ) -> dict[str, Any]:
        clean_path = path.lstrip("/")
        url = f"{self.base_url}/{clean_path}"

        last_exc: Exception | None = None
        for attempt in range(max_retries + 1):
            try:
                resp = self.session.request(
                    method=method,
                    url=url,
                    headers=self._headers(),
                    params=params,
                    json=json_body,
                    timeout=self.timeout,
                )
            except requests.RequestException as exc:
                last_exc = exc
                if attempt < max_retries:
                    delay = 2**attempt
                    logger.warning("Network error calling %s %s (%s); retrying in %ss", method, url, exc, delay)
                    time.sleep(delay)
                    continue
                raise NotebookAPIError(0, f"Network error calling {method} {url}: {exc}") from exc

            if resp.status_code in {429, 500, 502, 503, 504} and attempt < max_retries:
                delay = 2**attempt
                logger.warning(
                    "Transient HTTP %s from %s %s; retrying in %ss",
                    resp.status_code,
                    method,
                    url,
                    delay,
                )
                time.sleep(delay)
                continue

            if resp.status_code >= 400:
                raise self._build_error(resp, method, url)

            if not resp.text:
                return {}
            return resp.json()

        raise NotebookAPIError(0, f"Request failed after retries: {last_exc}")

    @staticmethod
    def _build_error(resp: requests.Response, method: str, url: str) -> NotebookAPIError:
        body = resp.text or ""
        hint = ""
        if "WORKSPACE_ACCOUNT_NOT_SUPPORTED" in body:
            hint = " (Hint: Gemini Notebook Public Preview only supports personal Google accounts, not Google Workspace accounts.)"
        elif resp.status_code == 401:
            hint = " (Hint: OAuth token expired or missing https://www.googleapis.com/auth/notebook scope. Re-run with --auth-only.)"
        elif resp.status_code == 403:
            hint = " (Hint: Ensure notebook.googleapis.com is enabled on your GCP project and you have logged into notebook.google.com at least once.)"

        return NotebookAPIError(
            status_code=resp.status_code,
            message=f"HTTP {resp.status_code} for {method} {url}: {body}{hint}",
            body=body,
        )

    def list_notebooks(self, owned_only: bool = True) -> list[dict[str, Any]]:
        """List all accessible notebooks across paginated results."""
        notebooks: list[dict[str, Any]] = []
        page_token: str | None = None

        while True:
            params: dict[str, Any] = {"pageSize": 100}
            if owned_only:
                params["filter"] = "notebook.is_owner = true"
            if page_token:
                params["pageToken"] = page_token

            data = self._request("GET", "notebooks", params=params)
            notebooks.extend(data.get("notebooks", []))
            page_token = data.get("nextPageToken")
            if not page_token:
                break

        return notebooks

    def create_notebook(self, display_name: str) -> dict[str, Any]:
        """Create a new notebook with the given display name."""
        return self._request("POST", "notebooks", json_body={"displayName": display_name})

    def find_or_create_notebook(self, display_name: str) -> tuple[dict[str, Any], bool]:
        """Find an owned notebook by exact displayName or create it if absent."""
        for nb in self.list_notebooks(owned_only=True):
            if nb.get("displayName") == display_name:
                return nb, False
        created = self.create_notebook(display_name)
        return created, True

    def list_sources(self, notebook_name: str) -> list[dict[str, Any]]:
        """List all sources inside a notebook."""
        sources: list[dict[str, Any]] = []
        page_token: str | None = None

        while True:
            params: dict[str, Any] = {"pageSize": 100}
            if page_token:
                params["pageToken"] = page_token

            data = self._request("GET", f"{notebook_name.lstrip('/')}/sources", params=params)
            sources.extend(data.get("sources", []))
            page_token = data.get("nextPageToken")
            if not page_token:
                break

        return sources

    def add_youtube_source(
        self,
        notebook_name: str,
        display_name: str,
        video_url: str,
    ) -> dict[str, Any]:
        """Add a YouTube video URL as a webContent source."""
        payload = {
            "displayName": display_name,
            "webContent": {"url": video_url},
        }
        return self._request("POST", f"{notebook_name.lstrip('/')}/sources", json_body=payload)

    def get_source(self, source_name: str) -> dict[str, Any]:
        """Fetch current metadata and processing state of a source."""
        return self._request("GET", source_name.lstrip("/"))

    def wait_for_sources(
        self,
        source_names: list[str],
        timeout_seconds: int = 180,
        poll_interval: int = 5,
    ) -> dict[str, dict[str, Any]]:
        """Poll sources until all reach a non-PROCESSING state or timeout elapses."""
        results: dict[str, dict[str, Any]] = {}
        pending = list(source_names)
        deadline = time.monotonic() + max(0, timeout_seconds)

        while pending:
            still_pending: list[str] = []
            for name in pending:
                src = self.get_source(name)
                results[name] = src
                state = str(src.get("state", "")).upper()
                if state in {"", "PROCESSING", "STATE_UNSPECIFIED"}:
                    still_pending.append(name)

            pending = still_pending
            if not pending:
                break
            if time.monotonic() >= deadline:
                logger.warning("Timed out waiting for %d source(s) to finish processing.", len(pending))
                break
            time.sleep(max(1, poll_interval))

        return results

    @staticmethod
    def notebook_web_url(notebook: dict[str, Any]) -> str:
        """Return the NotebookLM web URL for a notebook resource."""
        uri = notebook.get("uri")
        if isinstance(uri, str) and uri.strip():
            return uri.strip()
        name = str(notebook.get("name", ""))
        notebook_id = name.split("/")[-1] if "/" in name else name
        return f"https://notebooklm.google.com/notebook/{notebook_id}"
