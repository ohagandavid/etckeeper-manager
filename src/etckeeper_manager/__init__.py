"""Etckeeper Manager application package."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from etckeeper_manager.main import create_app, main

__all__ = ["create_app", "main"]


def __getattr__(name: str) -> Any:
    if name == "create_app":
        from etckeeper_manager.main import create_app

        return create_app
    if name == "main":
        from etckeeper_manager.main import main

        return main
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
