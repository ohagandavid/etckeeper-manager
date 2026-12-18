"""Authentication, CSRF, and template dependencies for web routes."""

from __future__ import annotations

import hmac
from collections.abc import Mapping
from typing import cast

from fastapi import HTTPException, Request
from starlette.responses import Response
from starlette.templating import Jinja2Templates

from etckeeper_manager.core.auth import new_csrf_token
from etckeeper_manager.core.config import Settings
from etckeeper_manager.helper_client import HelperClient


class AuthenticationRequired(Exception):
    """Raised when a protected endpoint is used without an admin session."""


def get_settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def get_helper(request: Request) -> HelperClient:
    return cast(HelperClient, request.app.state.helper)


def get_templates(request: Request) -> Jinja2Templates:
    return cast(Jinja2Templates, request.app.state.templates)


def require_admin(request: Request) -> None:
    if request.session.get("authenticated") is not True:
        raise AuthenticationRequired()


def ensure_csrf_token(request: Request) -> str:
    token = request.session.get("csrf_token")
    if isinstance(token, str) and token:
        return token
    token = new_csrf_token()
    request.session["csrf_token"] = token
    return token


def verify_csrf(request: Request, supplied: str | None) -> None:
    token = request.session.get("csrf_token")
    if (
        not isinstance(token, str)
        or not token
        or not isinstance(supplied, str)
        or not supplied
    ):
        raise HTTPException(status_code=403, detail="Invalid CSRF token")
    if not hmac.compare_digest(token.encode("utf-8"), supplied.encode("utf-8")):
        raise HTTPException(status_code=403, detail="Invalid CSRF token")


async def require_csrf(request: Request) -> None:
    form = await request.form()
    supplied = form.get("csrf_token")
    verify_csrf(request, supplied if isinstance(supplied, str) else None)


def render_template(
    request: Request,
    name: str,
    context: Mapping[str, object] | None = None,
    *,
    status_code: int = 200,
) -> Response:
    templates = get_templates(request)
    settings = get_settings(request)
    csrf_token = ensure_csrf_token(request)
    merged: dict[str, object] = {
        "app_name": settings.app_name,
        "csrf_token": csrf_token,
    }
    if context:
        merged.update(context)
    return templates.TemplateResponse(request, name, merged, status_code=status_code)
