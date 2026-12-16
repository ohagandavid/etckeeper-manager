"""Structured parsing of unified diff output for HTML rendering."""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from typing import Literal

_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


@dataclass(frozen=True)
class DiffLine:
    kind: Literal["add", "del", "context"]
    old_no: int | None
    new_no: int | None
    text: str


@dataclass(frozen=True)
class DiffHunk:
    header: str
    lines: tuple[DiffLine, ...]


@dataclass(frozen=True)
class ParsedDiff:
    old_path: str | None
    new_path: str | None
    hunks: tuple[DiffHunk, ...]
    binary: bool
    meta: tuple[str, ...]


def _header_path(raw: str) -> str:
    value = raw.split("\t", 1)[0].strip()
    if len(value) >= 2 and value.startswith('"') and value.endswith('"'):
        try:
            parts = shlex.split(value)
        except ValueError:
            return value
        if len(parts) == 1:
            return parts[0]
    return value


def _diff_git_paths(line: str) -> tuple[str | None, str | None]:
    rest = line[len("diff --git ") :].strip()
    try:
        parts = shlex.split(rest)
    except ValueError:
        parts = rest.split()
    if len(parts) == 2:
        return parts[0], parts[1]
    if " b/" in rest:
        left, _, right = rest.partition(" b/")
        return left, f"b/{right}"
    if len(parts) >= 2:
        return parts[0], parts[-1]
    return None, None


def _split_sections(lines: list[str]) -> list[list[str]]:
    sections: list[list[str]] = []
    current: list[str] = []
    for line in lines:
        if line.startswith("diff --git "):
            if any(item.strip() for item in current):
                sections.append(current)
            current = [line]
        else:
            current.append(line)
    if any(item.strip() for item in current):
        sections.append(current)
    return sections


def _parse_section(lines: list[str]) -> ParsedDiff:
    old_path: str | None = None
    new_path: str | None = None
    hunks: list[DiffHunk] = []
    meta: list[str] = []
    binary = False
    index = 0
    while index < len(lines):
        line = lines[index]
        if line.startswith("diff --git "):
            meta.append(line)
            parsed_old, parsed_new = _diff_git_paths(line)
            if old_path is None:
                old_path = parsed_old
            if new_path is None:
                new_path = parsed_new
            index += 1
            continue
        if line.startswith("Binary files ") or line == "GIT binary patch":
            binary = True
            meta.append(line)
            index += 1
            continue
        if line.startswith("--- "):
            old_path = _header_path(line[4:])
            index += 1
            continue
        if line.startswith("+++ "):
            new_path = _header_path(line[4:])
            index += 1
            continue
        if line.startswith("@@"):
            match = _HUNK_RE.match(line)
            if match is None:
                meta.append(line)
                index += 1
                continue
            old_no = int(match.group(1))
            new_no = int(match.group(3))
            index += 1
            hunk_lines: list[DiffLine] = []
            while index < len(lines):
                inner = lines[index]
                if inner.startswith("diff --git ") or inner.startswith("@@"):
                    break
                if inner.startswith("\\"):
                    index += 1
                    continue
                if inner.startswith("+"):
                    hunk_lines.append(DiffLine("add", None, new_no, inner[1:]))
                    new_no += 1
                    index += 1
                    continue
                if inner.startswith("-"):
                    hunk_lines.append(DiffLine("del", old_no, None, inner[1:]))
                    old_no += 1
                    index += 1
                    continue
                if inner.startswith(" "):
                    hunk_lines.append(DiffLine("context", old_no, new_no, inner[1:]))
                    old_no += 1
                    new_no += 1
                    index += 1
                    continue
                break
            hunks.append(DiffHunk(header=line, lines=tuple(hunk_lines)))
            continue
        meta.append(line)
        index += 1
    return ParsedDiff(
        old_path=old_path,
        new_path=new_path,
        hunks=tuple(hunks),
        binary=binary,
        meta=tuple(meta),
    )


def parse_unified_diff(patch: str) -> list[ParsedDiff]:
    """Parse a unified diff patch into structured sections and hunks."""
    if not patch:
        return []
    lines = patch.splitlines()
    return [_parse_section(section) for section in _split_sections(lines)]
