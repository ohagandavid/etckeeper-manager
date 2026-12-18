"""Shared JSON request protocol for helper transports."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import cast

from etckeeper_manager.helper.errors import HelperError
from etckeeper_manager.helper.service import HelperService


def error_payload(
    code: str, message: str, details: dict[str, object] | None = None
) -> dict[str, object]:
    return {
        "ok": False,
        "error": {"code": code, "message": message, "details": details or {}},
    }


def handle_request(service: HelperService, raw: str) -> dict[str, object]:
    """Parse and execute one JSON request, returning its protocol response."""
    try:
        request = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return error_payload("INVALID_REQUEST", "Request is not valid JSON")
    if not isinstance(request, dict):
        return error_payload("INVALID_REQUEST", "Request must be a JSON object")
    op = request.get("op")
    if not isinstance(op, str) or not op:
        return error_payload("INVALID_REQUEST", "Request is missing an op string")
    params = request.get("params", {})
    if params is None:
        params = {}
    if not isinstance(params, dict):
        return error_payload("INVALID_REQUEST", "Request params must be an object")
    try:
        data = service.handle(op, cast(Mapping[str, object], params))
    except HelperError as exc:
        return error_payload(exc.code, exc.message, exc.details)
    return {"ok": True, "data": data}
