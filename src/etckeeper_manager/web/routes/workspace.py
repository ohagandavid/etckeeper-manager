"""Workspace route (replaced with the full read UI in a later task)."""

from __future__ import annotations

from fastapi import APIRouter, Request
from starlette.responses import Response

from etckeeper_manager.web.deps import render_template, require_admin

router = APIRouter()


@router.get("/")
async def workspace_home(request: Request) -> Response:
    require_admin(request)
    return render_template(request, "workspace.html")
