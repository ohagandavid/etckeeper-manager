"""Web route registration."""

from __future__ import annotations

from fastapi import APIRouter

from etckeeper_manager.web.routes import auth, settings, workspace


def get_routers() -> list[APIRouter]:
    return [auth.router, workspace.router, settings.router]
