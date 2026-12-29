"""Validated worktree file operations and etckeeper-backed commits."""

from __future__ import annotations

import os
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from etckeeper_manager.helper.errors import HelperError
from etckeeper_manager.helper.etckeeper import EtckeeperRunner
from etckeeper_manager.helper.git import MAX_TEXT_BYTES, FileContent, GitRepo
from etckeeper_manager.helper.metadata import (
    MetadataOp,
    apply_metadata,
    filter_metadata,
    parse_etckeeper_metadata,
)
from etckeeper_manager.helper.paths import validate_rel_path


@dataclass
class PathSnapshot:
    kind: Literal["missing", "file", "symlink"]
    data: bytes = b""
    mode: int | None = None
    uid: int | None = None
    gid: int | None = None
    link_target: str | None = None


def _base_and_target(root: Path, rel_path: str) -> tuple[Path, Path]:
    normalized = validate_rel_path(rel_path)
    base = root.resolve()
    target = base / normalized
    current = base
    parts = normalized.split("/")
    for part in parts[:-1]:
        current = current / part
        if current.is_symlink():
            raise HelperError("INVALID_PATH", "Path traverses a symlink directory")
    resolved_parent = target.parent.resolve(strict=False)
    if not resolved_parent.is_relative_to(base):
        raise HelperError("INVALID_PATH", "Path escapes repository root")
    return base, target


def _ensure_parent(base: Path, target: Path) -> None:
    if target.parent == base:
        return
    resolved = target.parent.resolve(strict=False)
    if not resolved.is_relative_to(base):
        raise HelperError("INVALID_PATH", "Path escapes repository root")
    target.parent.mkdir(parents=True, exist_ok=True)


def _apply_ownership(path: Path, uid: int | None, gid: int | None) -> None:
    if uid is None and gid is None:
        return
    current = path.stat()
    desired_uid = uid if uid is not None else current.st_uid
    desired_gid = gid if gid is not None else current.st_gid
    if desired_uid == current.st_uid and desired_gid == current.st_gid:
        return
    try:
        os.chown(path, desired_uid, desired_gid)
    except OSError as exc:
        raise HelperError(
            "WRITE_FAILED", f"Failed to set file ownership: {exc}"
        ) from exc


def write_bytes_atomic(
    root: Path,
    rel_path: str,
    data: bytes,
    *,
    mode: int | None = None,
    uid: int | None = None,
    gid: int | None = None,
    replace_link: bool = False,
) -> None:
    """Atomically write bytes to a validated path under root."""
    base, target = _base_and_target(root, rel_path)
    existing_stat: os.stat_result | None = None
    if target.is_symlink():
        if not replace_link:
            raise HelperError("INVALID_PATH", "Refusing to write through a symlink")
    elif target.exists():
        if not target.is_file():
            raise HelperError("INVALID_PATH", "Target is not a regular file")
        existing_stat = target.stat()
    _ensure_parent(base, target)
    final_mode = mode
    if final_mode is None:
        final_mode = (
            stat.S_IMODE(existing_stat.st_mode) if existing_stat is not None else 0o644
        )
    final_uid = (
        uid
        if uid is not None
        else (existing_stat.st_uid if existing_stat is not None else None)
    )
    final_gid = (
        gid
        if gid is not None
        else (existing_stat.st_gid if existing_stat is not None else None)
    )
    fd, temp_name = tempfile.mkstemp(prefix=".etckeeper-manager-", dir=target.parent)
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        _apply_ownership(temp_path, final_uid, final_gid)
        os.chmod(temp_path, final_mode)
        os.replace(temp_path, target)
    except HelperError:
        try:
            temp_path.unlink()
        except FileNotFoundError:
            pass
        raise
    except OSError as exc:
        try:
            temp_path.unlink()
        except FileNotFoundError:
            pass
        raise HelperError("WRITE_FAILED", f"Failed to write {rel_path}: {exc}") from exc


def delete_worktree_entry(root: Path, rel_path: str) -> None:
    """Delete a file or symlink (never following symlinks) under root."""
    _base, target = _base_and_target(root, rel_path)
    if target.is_symlink():
        try:
            target.unlink()
        except FileNotFoundError:
            pass
        return
    if target.is_dir():
        raise HelperError("INVALID_PATH", "Refusing to delete a directory")
    try:
        target.unlink()
    except FileNotFoundError:
        return


def _replace_symlink(base: Path, target: Path, destination: str) -> None:
    _ensure_parent(base, target)
    with tempfile.TemporaryDirectory(dir=target.parent) as staging:
        link = Path(staging) / "link"
        link.symlink_to(destination)
        os.replace(link, target)


def restore_entry_from_ref(
    git: GitRepo, root: Path, path: str, ref: str, *, has_metadata: bool
) -> None:
    """Restore one tracked entry from ref into the worktree without moving HEAD."""
    normalized = validate_rel_path(path)
    entry = git.entry_at(ref, normalized)
    if entry is None:
        raise HelperError(
            "PATH_NOT_FOUND", f"Path not found at source commit: {normalized}"
        )
    if entry.kind == "symlink":
        data = git.blob_bytes(entry.sha)
        link_target = data.decode("utf-8", errors="surrogateescape")
        base, target = _base_and_target(root, normalized)
        _replace_symlink(base, target, link_target)
        return
    data = git.blob_bytes(entry.sha)
    mode = stat.S_IMODE(int(entry.mode, 8))
    # Publish privately until the recorded owner, group and mode are applied.
    if has_metadata:
        write_bytes_atomic(
            root,
            normalized,
            data,
            mode=0o600,
            uid=os.geteuid(),
            gid=os.getegid(),
            replace_link=True,
        )
    else:
        write_bytes_atomic(root, normalized, data, mode=mode, replace_link=True)


def snapshot_path(root: Path, rel_path: str) -> PathSnapshot:
    _base, target = _base_and_target(root, rel_path)
    if target.is_symlink():
        return PathSnapshot(kind="symlink", link_target=os.readlink(target))
    if target.exists():
        if not target.is_file():
            raise HelperError("INVALID_PATH", "Target is not a regular file or symlink")
        current = target.stat()
        return PathSnapshot(
            kind="file",
            data=target.read_bytes(),
            mode=stat.S_IMODE(current.st_mode),
            uid=current.st_uid,
            gid=current.st_gid,
        )
    return PathSnapshot(kind="missing")


def restore_snapshot(root: Path, rel_path: str, snapshot: PathSnapshot) -> None:
    base, target = _base_and_target(root, rel_path)
    if snapshot.kind == "missing":
        if target.is_symlink() or target.exists():
            delete_worktree_entry(root, rel_path)
        return
    if snapshot.kind == "file":
        write_bytes_atomic(
            root,
            rel_path,
            snapshot.data,
            mode=snapshot.mode,
            uid=snapshot.uid,
            gid=snapshot.gid,
            replace_link=True,
        )
        return
    if snapshot.link_target is None:
        raise HelperError("WRITE_FAILED", "Missing symlink target in snapshot")
    _replace_symlink(base, target, snapshot.link_target)


def read_worktree_file(
    root: Path, rel_path: str, *, ref: str = "working-tree"
) -> FileContent:
    """Read a regular file or symlink from the worktree for display."""
    normalized = validate_rel_path(rel_path)
    _base, target = _base_and_target(root, normalized)
    if target.is_symlink():
        try:
            link_target = os.readlink(target)
        except FileNotFoundError:
            return FileContent(
                path=normalized,
                ref=ref,
                kind="missing",
                content=None,
                size=0,
                mode=None,
                editable=False,
                truncated=False,
            )
        except OSError as exc:
            raise HelperError(
                "READ_FAILED", f"Failed to read {normalized}: {exc}"
            ) from exc
        data = link_target.encode("utf-8", errors="surrogateescape")
        return FileContent(
            path=normalized,
            ref=ref,
            kind="symlink",
            content=data.decode("utf-8", errors="replace"),
            size=len(data),
            mode="120000",
            editable=False,
            truncated=False,
        )
    try:
        fd = os.open(
            target,
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0),
        )
    except FileNotFoundError:
        return FileContent(
            path=normalized,
            ref=ref,
            kind="missing",
            content=None,
            size=0,
            mode=None,
            editable=False,
            truncated=False,
        )
    except OSError as exc:
        raise HelperError("READ_FAILED", f"Failed to read {normalized}: {exc}") from exc
    try:
        with os.fdopen(fd, "rb") as handle:
            current = os.fstat(handle.fileno())
            if not stat.S_ISREG(current.st_mode):
                return FileContent(
                    path=normalized,
                    ref=ref,
                    kind="missing",
                    content=None,
                    size=0,
                    mode=None,
                    editable=False,
                    truncated=False,
                )
            mode = "100755" if current.st_mode & 0o111 else "100644"
            data = handle.read(MAX_TEXT_BYTES + 1)
    except OSError as exc:
        raise HelperError("READ_FAILED", f"Failed to read {normalized}: {exc}") from exc
    size = current.st_size
    truncated = len(data) > MAX_TEXT_BYTES
    if truncated:
        data = data[:MAX_TEXT_BYTES]
    if b"\x00" in data:
        return FileContent(
            path=normalized,
            ref=ref,
            kind="binary",
            content=None,
            size=size,
            mode=mode,
            editable=False,
            truncated=truncated,
        )
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        if not truncated:
            return FileContent(
                path=normalized,
                ref=ref,
                kind="binary",
                content=None,
                size=size,
                mode=mode,
                editable=False,
                truncated=False,
            )
        text = data.decode("utf-8", errors="replace")
    return FileContent(
        path=normalized,
        ref=ref,
        kind="file",
        content=text,
        size=size,
        mode=mode,
        editable=False,
        truncated=truncated,
    )


def metadata_snapshot_for_commit(root: Path) -> PathSnapshot:
    """The upstream metadata hook truncates .etckeeper in place."""
    snapshot = snapshot_path(root, ".etckeeper")
    if snapshot.kind == "symlink" or (
        snapshot.kind == "file" and (root / ".etckeeper").lstat().st_nlink != 1
    ):
        raise HelperError("INVALID_PATH", "Unsafe .etckeeper link")
    return snapshot


def commit_change(
    git: GitRepo, etckeeper: EtckeeperRunner, message: str, before: str, path: str
) -> str:
    """Require a new commit containing the requested worktree entry."""
    sha = etckeeper.commit(message)
    if sha == before or git.entry_at(sha, path) is None or path in git.dirty_paths():
        raise HelperError("COMMIT_FAILED", f"etckeeper did not commit {path}")
    return sha


def clear_staged_path(git: GitRepo, rel_path: str) -> None:
    try:
        git.run_text(["reset", "-q", "--", rel_path])
    except HelperError:
        pass


def _metadata_from_ref(git: GitRepo, ref: str, path: str) -> list[MetadataOp]:
    entry = git.entry_at(ref, ".etckeeper")
    if entry is None or entry.kind != "file":
        return []
    try:
        text = git.blob_bytes(entry.sha).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HelperError(
            "METADATA_INVALID", "Metadata file is not valid UTF-8"
        ) from exc
    ops = parse_etckeeper_metadata(text)
    return filter_metadata(ops, {path})


def edit_file(
    git: GitRepo,
    etckeeper: EtckeeperRunner,
    root: Path,
    path: str,
    content: str,
    message: str,
) -> str:
    """Validate and atomically edit a tracked text file, then commit it."""
    normalized = validate_rel_path(path)
    if normalized == ".etckeeper":
        raise HelperError("INVALID_PATH", "etckeeper manages its own metadata")
    git.ensure_clean()
    before = git.head_sha()
    file_info = git.file_content(normalized, "HEAD")
    if file_info.kind == "missing":
        raise HelperError("PATH_NOT_FOUND", f"Path is not tracked: {normalized}")
    if file_info.kind == "symlink":
        raise HelperError("NOT_EDITABLE", "Symlinks cannot be edited in place")
    if file_info.kind != "file" or not file_info.editable:
        raise HelperError(
            "NOT_EDITABLE", "Only UTF-8 text files up to 1 MiB can be edited"
        )
    try:
        data = content.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise HelperError("INVALID_CONTENT", "Content is not valid UTF-8") from exc
    if len(data) > MAX_TEXT_BYTES:
        raise HelperError("FILE_TOO_LARGE", "Content exceeds the 1 MiB edit limit")
    snapshot = snapshot_path(root, normalized)
    if snapshot.kind != "file":
        raise HelperError("NOT_EDITABLE", "Tracked file is missing from the worktree")
    metadata_snapshot = metadata_snapshot_for_commit(root)
    try:
        write_bytes_atomic(
            root,
            normalized,
            data,
            mode=snapshot.mode,
            uid=snapshot.uid,
            gid=snapshot.gid,
        )
        return commit_change(git, etckeeper, message, before, normalized)
    except Exception:
        # Later hooks can fail after Git has already committed.
        if git.head_sha() != before:
            raise
        restore_snapshot(root, normalized, snapshot)
        restore_snapshot(root, ".etckeeper", metadata_snapshot)
        clear_staged_path(git, normalized)
        clear_staged_path(git, ".etckeeper")
        raise


def restore_file(
    git: GitRepo,
    etckeeper: EtckeeperRunner,
    root: Path,
    path: str,
    source_ref: str,
    message: str,
) -> str:
    """Restore one path from source_ref and commit it via etckeeper."""
    normalized = validate_rel_path(path)
    if normalized == ".etckeeper":
        raise HelperError("INVALID_PATH", "etckeeper manages its own metadata")
    git.ensure_clean()
    before = git.head_sha()
    source_ref = git.resolve_commit(source_ref)
    if git.entry_at(source_ref, normalized) is None:
        raise HelperError(
            "PATH_NOT_FOUND", f"Path not found at source commit: {normalized}"
        )
    if git.entry_at(before, normalized) is None:
        _, target = _base_and_target(root, normalized)
        if target.is_symlink() or target.exists():
            raise HelperError("TREE_DIRTY", "Refusing to replace an untracked path")
        if git.is_ignored(normalized):
            raise HelperError("INVALID_PATH", "Cannot restore a Git-ignored path")
    snapshot = snapshot_path(root, normalized)
    metadata_snapshot = metadata_snapshot_for_commit(root)
    ops = _metadata_from_ref(git, source_ref, normalized)
    try:
        restore_entry_from_ref(
            git,
            root,
            normalized,
            source_ref,
            has_metadata=any(op.kind == "chmod" for op in ops),
        )
        apply_metadata(ops, root)
        return commit_change(git, etckeeper, message, before, normalized)
    except Exception:
        # Later hooks can fail after Git has already committed.
        if git.head_sha() != before:
            raise
        restore_snapshot(root, normalized, snapshot)
        restore_snapshot(root, ".etckeeper", metadata_snapshot)
        clear_staged_path(git, normalized)
        clear_staged_path(git, ".etckeeper")
        raise
