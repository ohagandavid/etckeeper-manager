"""Validation of paths relative to /etc and Git revision references."""

from __future__ import annotations

import re

from etckeeper_manager.helper.errors import HelperError

_HEX_REF_RE = re.compile(r"^[0-9a-fA-F]{4,64}$")
_NAME_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/@+^~-]*$")


def validate_rel_path(path: str) -> str:
    """Validate and normalize a POSIX path relative to /etc."""
    if not path or "\x00" in path or "\n" in path or "\r" in path:
        raise HelperError("INVALID_PATH", "Path must be a non-empty relative path")
    if path.startswith("/") or path.endswith("/"):
        raise HelperError("INVALID_PATH", "Path must be relative to /etc")
    segments = path.split("/")
    for segment in segments:
        if segment in ("", ".", "..") or segment == ".git":
            raise HelperError("INVALID_PATH", "Path contains an invalid segment")
    return "/".join(segments)


def validate_ref(ref: str) -> str:
    """Validate a Git reference or object id before passing it to git."""
    if not ref or "\x00" in ref or "\n" in ref or "\r" in ref:
        raise HelperError("INVALID_REF", "Reference must not be empty")
    if ref.startswith("-"):
        raise HelperError("INVALID_REF", "Reference must not start with '-'")
    if ref == "HEAD":
        return ref
    if _HEX_REF_RE.fullmatch(ref):
        return ref
    if not _NAME_REF_RE.fullmatch(ref):
        raise HelperError("INVALID_REF", "Reference contains unsupported characters")
    if (
        ".." in ref
        or "@{" in ref
        or "//" in ref
        or ref.endswith("/")
        or ref.endswith(".")
        or ref.endswith(".lock")
    ):
        raise HelperError("INVALID_REF", "Reference has an invalid form")
    return ref
