"""Error type shared by the helper and app-side helper client."""

from __future__ import annotations


class HelperError(Exception):
    """Structured domain error returned across the helper protocol."""

    def __init__(
        self,
        code: str,
        message: str,
        details: dict[str, object] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details: dict[str, object] = details or {}
