"""Settings page routes."""

from __future__ import annotations

from urllib.parse import urlencode

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse
from starlette.responses import Response

from etckeeper_manager.helper.config import BOOLEAN_KEYS, EDITABLE_KEYS
from etckeeper_manager.helper.errors import HelperError
from etckeeper_manager.web.deps import (
    get_helper,
    render_template,
    require_admin,
    verify_csrf,
)

router = APIRouter()


def _settings_error_message(exc: HelperError) -> str:
    raw_paths = exc.details.get("paths")
    if isinstance(raw_paths, list) and raw_paths:
        joined = ", ".join(str(item) for item in raw_paths)
        return f"{exc.message}: {joined}"
    return exc.message


def _as_fields(data: dict[str, object]) -> dict[str, object]:
    raw = data.get("fields")
    if isinstance(raw, dict):
        return {str(key): value for key, value in raw.items()}
    return {}


def _as_choices(data: dict[str, object]) -> dict[str, list[str]]:
    raw = data.get("choices")
    choices: dict[str, list[str]] = {}
    if isinstance(raw, dict):
        for key, value in raw.items():
            if isinstance(key, str) and isinstance(value, list):
                choices[key] = [str(item) for item in value]
    return choices


def _as_readonly(data: dict[str, object]) -> dict[str, object]:
    raw = data.get("readonly")
    if isinstance(raw, dict):
        return {str(key): value for key, value in raw.items()}
    return {"VCS": "git"}


async def render_settings(
    request: Request,
    *,
    notice: str | None = None,
    error: str | None = None,
    status_code: int = 200,
) -> Response:
    helper = get_helper(request)
    fields: dict[str, object] = {}
    choices: dict[str, list[str]] = {}
    readonly: dict[str, object] = {"VCS": "git"}
    apt_tag_enabled = True
    try:
        config_data = helper.call("get_config", {})
        status_data = helper.call("status", {})
    except HelperError as exc:
        if error is None:
            error = _settings_error_message(exc)
            status_code = 409 if exc.code == "TREE_DIRTY" else 400
    else:
        fields = _as_fields(config_data)
        choices = _as_choices(config_data)
        readonly = _as_readonly(config_data)
        raw_enabled = status_data.get("apt_tag_enabled")
        apt_tag_enabled = raw_enabled if isinstance(raw_enabled, bool) else True
    return render_template(
        request,
        "settings.html",
        {
            "fields": fields,
            "choices": choices,
            "readonly": readonly,
            "apt_tag_enabled": apt_tag_enabled,
            "editable_keys": list(EDITABLE_KEYS),
            "boolean_keys": list(BOOLEAN_KEYS),
            "notice": notice,
            "error": error,
        },
        status_code=status_code,
    )


@router.get("/settings")
async def settings_page(request: Request, notice: str | None = None) -> Response:
    require_admin(request)
    return await render_settings(request, notice=notice)


@router.post("/settings/etckeeper")
async def update_etckeeper_settings(request: Request) -> Response:
    require_admin(request)
    form = await request.form()
    supplied = form.get("csrf_token")
    verify_csrf(request, supplied if isinstance(supplied, str) else None)
    values: dict[str, object] = {}
    for key in EDITABLE_KEYS:
        raw = form.get(key)
        if key in BOOLEAN_KEYS:
            values[key] = isinstance(raw, str) and raw.lower() in (
                "1",
                "on",
                "true",
            )
        else:
            values[key] = raw if isinstance(raw, str) else ""
    helper = get_helper(request)
    try:
        result = helper.call("update_config", {"values": values})
    except HelperError as exc:
        return await render_settings(
            request,
            error=_settings_error_message(exc),
            status_code=409 if exc.code == "TREE_DIRTY" else 400,
        )
    changed = result.get("changed")
    notice = "Configuration updated" if changed else "No configuration changes"
    location = "/settings?" + urlencode({"notice": notice})
    return RedirectResponse(location, status_code=303)


@router.post("/settings/apt-tag")
async def update_apt_tag_settings(request: Request) -> Response:
    require_admin(request)
    form = await request.form()
    supplied = form.get("csrf_token")
    verify_csrf(request, supplied if isinstance(supplied, str) else None)
    raw_enabled = form.get("enabled")
    enabled = isinstance(raw_enabled, str) and raw_enabled.lower() in (
        "1",
        "on",
        "true",
    )
    helper = get_helper(request)
    try:
        helper.call("set_apt_tag", {"enabled": enabled})
    except HelperError as exc:
        return await render_settings(
            request,
            error=_settings_error_message(exc),
            status_code=409 if exc.code == "TREE_DIRTY" else 400,
        )
    location = "/settings?" + urlencode({"notice": "Apt tagging updated"})
    return RedirectResponse(location, status_code=303)
