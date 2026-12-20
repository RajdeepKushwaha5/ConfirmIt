"""Shared FastAPI dependencies: settings, a DB session per request, the Kipps client."""

import hmac
from collections.abc import Iterator

from fastapi import HTTPException, Request, status
from sqlalchemy.orm import Session

from app.config import Settings
from app.integrations.kipps import KippsPort


def get_settings_dep(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_session(request: Request) -> Iterator[Session]:
    with request.app.state.session_factory() as session:
        yield session


def get_kipps(request: Request) -> KippsPort:
    kipps: KippsPort = request.app.state.kipps
    return kipps


def require_callback_token(token: str, settings: Settings) -> None:
    """Kipps -> backend calls carry a long secret in the URL path (Kipps sends no signature)."""
    expected = settings.kipps_callback_token
    if not expected:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "callbacks are not configured")
    if not hmac.compare_digest(token.encode(), expected.encode()):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not found")
