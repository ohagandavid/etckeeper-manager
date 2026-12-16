"""Web route registration."""

from __future__ import annotations

from fastapi import APIRouter

from etckeeper_manager.web.routes import auth, workspace


def get_routers() -> list[APIRouter]:
    return [auth.router, workspace.router]
