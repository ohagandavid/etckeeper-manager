"""Parsing, validation, and preservation-preserving updates for etckeeper.conf."""

from __future__ import annotations

import re
from collections.abc import Mapping

from etckeeper_manager.helper.errors import HelperError

EDITABLE_KEYS = (
    "HIGHLEVEL_PACKAGE_MANAGER",
    "LOWLEVEL_PACKAGE_MANAGER",
    "AVOID_DAILY_AUTOCOMMITS",
    "AVOID_SPECIAL_FILE_WARNING",
    "AVOID_COMMIT_BEFORE_INSTALL",
    "PUSH_REMOTE",
    "GIT_COMMIT_OPTIONS",
)

BOOLEAN_KEYS = (
    "AVOID_DAILY_AUTOCOMMITS",
    "AVOID_SPECIAL_FILE_WARNING",
    "AVOID_COMMIT_BEFORE_INSTALL",
)

CHOICES = {
    "HIGHLEVEL_PACKAGE_MANAGER": (
        "apt",
        "dnf",
        "yum",
        "zypper",
        "pacman",
        "apk",
    ),
    "LOWLEVEL_PACKAGE_MANAGER": ("dpkg", "rpm", "pacman", "apk"),
}

_DEFAULTS: dict[str, str | bool] = {
    "HIGHLEVEL_PACKAGE_MANAGER": "apt",
    "LOWLEVEL_PACKAGE_MANAGER": "dpkg",
    "AVOID_DAILY_AUTOCOMMITS": False,
    "AVOID_SPECIAL_FILE_WARNING": False,
    "AVOID_COMMIT_BEFORE_INSTALL": False,
    "PUSH_REMOTE": "",
    "GIT_COMMIT_OPTIONS": "",
}

_ASSIGN_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")
_REMOTE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_SAFE_COMMIT_OPTIONS = frozenset(
    {
        "-q",
        "--quiet",
        "-v",
        "--verbose",
        "-s",
        "--signoff",
        "-S",
        "--gpg-sign",
        "--no-gpg-sign",
        "--allow-empty",
        "--no-status",
        "--no-edit",
    }
)


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    return value


def _parse_active_assignments(text: str) -> dict[str, str]:
    active: dict[str, str] = {}
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = _ASSIGN_RE.match(raw_line)
        if match is None:
            continue
        active[match.group(1)] = _unquote(match.group(2))
    return active


def _has_control(value: str) -> bool:
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _validate_updates(
    text: str, updates: Mapping[str, object]
) -> dict[str, str | bool]:
    active = _parse_active_assignments(text)
    if active.get("VCS", "git") != "git":
        raise HelperError(
            "CONFIG_READ_ONLY", 'Only VCS="git" configuration is supported'
        )
    validated: dict[str, str | bool] = {}
    for key, value in updates.items():
        if key == "VCS":
            if value != "git":
                raise HelperError(
                    "CONFIG_READ_ONLY", "VCS is read-only and must remain git"
                )
            continue
        if key not in EDITABLE_KEYS:
            raise HelperError("CONFIG_INVALID", f"Unsupported configuration key: {key}")
        if key in BOOLEAN_KEYS:
            if not isinstance(value, bool):
                raise HelperError("CONFIG_INVALID", f"{key} must be a boolean")
            validated[key] = value
            continue
        if not isinstance(value, str):
            raise HelperError("CONFIG_INVALID", f"{key} must be a string")
        if _has_control(value):
            raise HelperError(
                "CONFIG_INVALID",
                f"{key} contains invalid control characters",
            )
        if key in CHOICES:
            if value not in CHOICES[key]:
                raise HelperError("CONFIG_INVALID", f"Unsupported value for {key}")
            validated[key] = value
        elif key == "PUSH_REMOTE":
            tokens = value.split()
            if any(not _REMOTE_RE.fullmatch(token) for token in tokens):
                raise HelperError(
                    "CONFIG_INVALID", "Invalid remote name in PUSH_REMOTE"
                )
            validated[key] = " ".join(tokens)
        elif key == "GIT_COMMIT_OPTIONS":
            if any(token not in _SAFE_COMMIT_OPTIONS for token in value.split()):
                raise HelperError("CONFIG_INVALID", "Invalid GIT_COMMIT_OPTIONS value")
            validated[key] = value
    return validated


def parse_etckeeper_config(text: str) -> dict[str, str | bool]:
    """Return effective whitelisted configuration values."""
    active = _parse_active_assignments(text)
    result: dict[str, str | bool] = {"VCS": "git"}
    for key in EDITABLE_KEYS:
        if key in active:
            raw = active[key]
            if key in BOOLEAN_KEYS:
                result[key] = raw.strip() == "1"
            else:
                result[key] = raw
        else:
            result[key] = _DEFAULTS[key]
    return result


def _leading_whitespace(line: str) -> str:
    return line[: len(line) - len(line.lstrip())]


def _comment_out(line: str) -> str:
    indent = _leading_whitespace(line)
    return f"{indent}#{line[len(indent) :]}"


def update_etckeeper_config(text: str, updates: Mapping[str, object]) -> str:
    """Validate and apply whitelisted updates while preserving other lines."""
    validated = _validate_updates(text, updates)
    lines = text.splitlines()
    appended = False
    for key in EDITABLE_KEYS:
        if key not in validated:
            continue
        value = validated[key]
        active_pattern = re.compile(rf"^\s*{re.escape(key)}\s*=")
        commented_pattern = re.compile(rf"^\s*#\s*{re.escape(key)}\s*=")
        active_indices = [
            index for index, line in enumerate(lines) if active_pattern.match(line)
        ]
        commented_indices = [
            index for index, line in enumerate(lines) if commented_pattern.match(line)
        ]
        if key in BOOLEAN_KEYS:
            if value is True:
                if active_indices:
                    for index in active_indices:
                        indent = _leading_whitespace(lines[index])
                        lines[index] = f"{indent}{key}=1"
                elif commented_indices:
                    index = commented_indices[0]
                    indent = _leading_whitespace(lines[index])
                    lines[index] = f"{indent}{key}=1"
                else:
                    lines.append(f"{key}=1")
                    appended = True
            else:
                if active_indices:
                    for index in active_indices:
                        lines[index] = _comment_out(lines[index])
                elif not commented_indices:
                    lines.append(f"#{key}=1")
                    appended = True
        else:
            replacement = f'{key}="{value}"'
            if active_indices:
                for index in active_indices:
                    indent = _leading_whitespace(lines[index])
                    lines[index] = f"{indent}{replacement}"
            elif commented_indices:
                index = commented_indices[0]
                indent = _leading_whitespace(lines[index])
                lines[index] = f"{indent}{replacement}"
            else:
                lines.append(replacement)
                appended = True
    if not lines:
        return ""
    result = "\n".join(lines)
    if text.endswith("\n") or appended:
        result += "\n"
    return result
