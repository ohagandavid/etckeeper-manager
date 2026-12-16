"""Login and logout routes."""

from __future__ import annotations

import asyncio
import hmac

from fastapi import APIRouter, Request
from starlette.responses import RedirectResponse, Response

from etckeeper_manager.core.auth import new_csrf_token, verify_password
from etckeeper_manager.web.deps import (
    get_settings,
    render_template,
    require_admin,
    verify_csrf,
)

router = APIRouter()


@router.get("/login")
async def login_page(request: Request) -> Response:
    if request.session.get("authenticated") is True:
        return RedirectResponse("/", status_code=303)
    return render_template(request, "login.html", {"error": None})


@router.post("/login")
async def login_submit(request: Request) -> Response:
    form = await request.form()
    supplied = form.get("csrf_token")
    verify_csrf(request, supplied if isinstance(supplied, str) else None)
    settings = get_settings(request)
    username = form.get("username")
    password = form.get("password")
    if not isinstance(username, str):
        username = ""
    if not isinstance(password, str):
        password = ""
    valid_user = hmac.compare_digest(
        username.encode("utf-8"),
        settings.admin_username.encode("utf-8"),
    )
    valid_password = verify_password(password, settings.admin_password_hash)
    if not (valid_user and valid_password):
        await asyncio.sleep(0.2)
        return render_template(
            request,
            "login.html",
            {"error": "Invalid username or password"},
            status_code=401,
        )
    request.session.clear()
    request.session["authenticated"] = True
    request.session["csrf_token"] = new_csrf_token()
    return RedirectResponse("/", status_code=303)


@router.post("/logout")
async def logout(request: Request) -> Response:
    require_admin(request)
    form = await request.form()
    supplied = form.get("csrf_token")
    verify_csrf(request, supplied if isinstance(supplied, str) else None)
    request.session.clear()
    return RedirectResponse("/login", status_code=303)
