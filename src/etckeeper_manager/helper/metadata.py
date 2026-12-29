"""Parsing and application of etckeeper's .etckeeper metadata file."""

from __future__ import annotations

import os
import re
import shlex
import shutil
from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from etckeeper_manager.helper.errors import HelperError
from etckeeper_manager.helper.paths import validate_rel_path

_MODE_RE = re.compile(r"^[0-7]{3,4}$")
_OWNER_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")


def _metadata_path(raw_path: str) -> str:
    """Normalize real etckeeper `./`-prefixed metadata paths."""
    path = raw_path[2:] if raw_path.startswith("./") else raw_path
    return validate_rel_path(path)


@dataclass(frozen=True)
class MetadataOp:
    kind: Literal["chmod", "chown", "chgrp", "mkdir"]
    path: str
    value: str | None = None


def parse_etckeeper_metadata(text: str) -> list[MetadataOp]:
    """Parse supported etckeeper metadata lines into operations."""
    ops: list[MetadataOp] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            tokens = shlex.split(line)
        except ValueError as exc:
            raise HelperError(
                "METADATA_INVALID", f"Malformed metadata line: {line}"
            ) from exc
        # etckeeper records the repository directory itself. Never change /etc.
        if (
            len(tokens) == 4
            and tokens[0] == "maybe"
            and tokens[1] in ("chmod", "chown", "chgrp")
            and tokens[3] == "."
        ):
            continue
        if len(tokens) == 4 and tokens[0] == "maybe" and tokens[1] == "chmod":
            mode = tokens[2]
            if not _MODE_RE.fullmatch(mode):
                raise HelperError("METADATA_INVALID", f"Invalid metadata mode: {mode}")
            path = _metadata_path(tokens[3])
            ops.append(MetadataOp("chmod", path, mode))
        elif (
            len(tokens) == 4
            and tokens[0] == "maybe"
            and tokens[1] in ("chown", "chgrp")
        ):
            owner = tokens[2]
            if not _OWNER_RE.fullmatch(owner):
                raise HelperError(
                    "METADATA_INVALID", f"Invalid metadata owner: {owner}"
                )
            path = _metadata_path(tokens[3])
            kind: Literal["chown", "chgrp"] = (
                "chown" if tokens[1] == "chown" else "chgrp"
            )
            ops.append(MetadataOp(kind, path, owner))
        elif len(tokens) == 3 and tokens[0] == "mkdir" and tokens[1] == "-p":
            path = _metadata_path(tokens[2])
            ops.append(MetadataOp("mkdir", path, None))
        else:
            raise HelperError("METADATA_INVALID", f"Unsupported metadata line: {line}")
    return ops


def filter_metadata(
    ops: Sequence[MetadataOp],
    paths: AbstractSet[str],
    *,
    include_mkdirs: bool = False,
) -> list[MetadataOp]:
    """Filter metadata operations to selected paths and optional mkdirs."""
    result: list[MetadataOp] = []
    for op in ops:
        if op.kind == "mkdir":
            if include_mkdirs:
                result.append(op)
        elif op.path in paths:
            result.append(op)
    return result


def _safe_target(root: Path, rel_path: str) -> tuple[Path, Path]:
    normalized = validate_rel_path(rel_path)
    base = root.resolve()
    target = base / normalized
    if any(
        parent.is_symlink() for parent in target.parents if parent.is_relative_to(base)
    ):
        raise HelperError("INVALID_PATH", "Metadata traverses a symlink directory")
    resolved = target.parent.resolve(strict=False)
    if not resolved.is_relative_to(base):
        raise HelperError("INVALID_PATH", "Metadata path escapes root")
    return base, target


def apply_metadata(ops: Sequence[MetadataOp], root: Path) -> list[str]:
    """Apply metadata operations under root and return newly created dirs."""
    base = root.resolve()
    created: list[str] = []
    is_root = os.geteuid() == 0
    owners = {op.path for op in ops if op.kind == "chown"}
    groups = {op.path for op in ops if op.kind == "chgrp"}
    for op in ops:
        _base, target = _safe_target(root, op.path)
        if target.is_symlink():
            if op.kind == "mkdir":
                raise HelperError(
                    "INVALID_PATH", "Refusing metadata mkdir on a symlink"
                )
            continue
        if op.kind == "mkdir":
            if target.exists():
                if not target.is_dir():
                    raise HelperError(
                        "METADATA_INVALID",
                        f"Metadata mkdir target is not a directory: {op.path}",
                    )
                continue
            missing: list[str] = []
            current = target
            while current != base and not current.exists():
                missing.append(current.relative_to(base).as_posix())
                current = current.parent
            target.mkdir(parents=True, exist_ok=True)
            created.extend(reversed(missing))
            continue
        if not target.exists():
            continue
        if op.kind == "chmod":
            if op.value is None or not _MODE_RE.fullmatch(op.value):
                raise HelperError("METADATA_INVALID", "Invalid metadata chmod mode")
            try:
                # etckeeper omits owner/group records for root defaults.
                # Reset missing fields before chmod, since chown clears set-id.
                if is_root:
                    current_stat = target.lstat()
                    uid = 0 if op.path not in owners and current_stat.st_uid else -1
                    gid = 0 if op.path not in groups and current_stat.st_gid else -1
                    if uid != -1 or gid != -1:
                        os.chown(target, uid, gid, follow_symlinks=False)
                os.chmod(target, int(op.value, 8))
            except OSError as exc:
                raise HelperError(
                    "METADATA_APPLY_FAILED",
                    f"Failed to chmod {op.path}: {exc}",
                ) from exc
        elif op.kind == "chown":
            if op.value is None or not _OWNER_RE.fullmatch(op.value):
                raise HelperError("METADATA_INVALID", "Invalid metadata chown owner")
            if is_root:
                try:
                    shutil.chown(
                        target, user=int(op.value) if op.value.isdecimal() else op.value
                    )
                except (OSError, LookupError) as exc:
                    raise HelperError(
                        "METADATA_APPLY_FAILED",
                        f"Failed to chown {op.path}: {exc}",
                    ) from exc
        elif op.kind == "chgrp":
            if op.value is None or not _OWNER_RE.fullmatch(op.value):
                raise HelperError("METADATA_INVALID", "Invalid metadata chgrp group")
            if is_root:
                try:
                    shutil.chown(
                        target,
                        group=int(op.value) if op.value.isdecimal() else op.value,
                    )
                except (OSError, LookupError) as exc:
                    raise HelperError(
                        "METADATA_APPLY_FAILED",
                        f"Failed to chgrp {op.path}: {exc}",
                    ) from exc
    return created


def remove_empty_dirs(root: Path, rel_paths: Sequence[str]) -> None:
    """Remove empty directories at the given relative paths."""
    ordered = sorted(rel_paths, key=lambda value: value.count("/"), reverse=True)
    for rel_path in ordered:
        _base, target = _safe_target(root, rel_path)
        if target.is_symlink() or not target.is_dir():
            continue
        try:
            target.rmdir()
        except OSError:
            continue
