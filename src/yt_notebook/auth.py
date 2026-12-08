"""Authentication helpers for Gemini Notebook API (OAuth2 Desktop or ADC)."""

from __future__ import annotations

import logging
from pathlib import Path

import google.auth
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

logger = logging.getLogger(__name__)

NOTEBOOK_SCOPE = "https://www.googleapis.com/auth/notebook"
ADC_SCOPES = ["https://www.googleapis.com/auth/cloud-platform", NOTEBOOK_SCOPE]


def get_access_token(
    auth_mode: str,
    client_secrets_file: Path,
    token_file: Path,
    interactive: bool = False,
) -> str:
    """Return a valid Bearer access token for notebook.googleapis.com."""
    mode = auth_mode.strip().lower()
    if mode == "oauth":
        return _get_oauth_token(client_secrets_file, token_file, interactive=interactive)
    if mode == "adc":
        return _get_adc_token()
    raise ValueError(f"Unsupported auth_mode '{auth_mode}'. Expected 'oauth' or 'adc'.")


def _get_oauth_token(
    client_secrets_file: Path,
    token_file: Path,
    interactive: bool,
) -> str:
    creds: Credentials | None = None
    scopes = [NOTEBOOK_SCOPE]

    if token_file.exists():
        creds = Credentials.from_authorized_user_file(str(token_file), scopes=scopes)

    if creds and creds.valid:
        assert creds.token is not None
        return creds.token

    if creds and creds.expired and creds.refresh_token:
        logger.info("Refreshing OAuth access token using %s", token_file)
        creds.refresh(Request())
        _save_token(token_file, creds)
        assert creds.token is not None
        return creds.token

    if not interactive:
        raise RuntimeError(
            "OAuth token is missing or cannot be refreshed without interaction. "
            "Run `python -m yt_notebook.main --auth-only` first."
        )

    if not client_secrets_file.exists():
        raise FileNotFoundError(
            f"OAuth client secrets file not found: {client_secrets_file}. "
            "Download a Desktop App OAuth client JSON from Google Cloud Console."
        )

    flow = InstalledAppFlow.from_client_secrets_file(str(client_secrets_file), scopes=scopes)
    creds = flow.run_local_server(port=0)
    _save_token(token_file, creds)
    assert creds.token is not None
    return creds.token


def _save_token(token_file: Path, creds: Credentials) -> None:
    token_file.parent.mkdir(parents=True, exist_ok=True)
    token_file.write_text(creds.to_json(), encoding="utf-8")


def _get_adc_token() -> str:
    creds, _ = google.auth.default(scopes=ADC_SCOPES)
    if not creds.valid or creds.expired:
        creds.refresh(Request())
    if not creds.token:
        raise RuntimeError("Failed to obtain access token from Application Default Credentials.")
    return creds.token
