"""Temporary rollback state machine with persisted deadline and recovery."""

from __future__ import annotations

import fcntl
import json
import os
import stat
import tempfile
import time
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

from etckeeper_manager.helper.errors import HelperError
from etckeeper_manager.helper.etckeeper import EtckeeperRunner
from etckeeper_manager.helper.files import (
    delete_worktree_entry,
    restore_entry_from_ref,
)
from etckeeper_manager.helper.git import GitRepo
from etckeeper_manager.helper.metadata import (
    MetadataOp,
    apply_metadata,
    filter_metadata,
    parse_etckeeper_metadata,
    remove_empty_dirs,
)
from etckeeper_manager.helper.paths import validate_rel_path

_GUARD_MESSAGE = (
    "Temporary rollback is active; finish or wait for timeout before "
    "committing or running apt."
)


def _req_str(data: Mapping[str, object], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str):
        raise HelperError("STATE_INVALID", f"Invalid rollback state field: {key}")
    return value


def _req_int(data: Mapping[str, object], key: str) -> int:
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise HelperError("STATE_INVALID", f"Invalid rollback state field: {key}")
    return value


def _req_str_tuple(
    data: Mapping[str, object], key: str, *, required: bool = True
) -> tuple[str, ...]:
    value = data.get(key)
    if value is None and not required:
        return ()
    if not isinstance(value, list):
        raise HelperError("STATE_INVALID", f"Invalid rollback state field: {key}")
    items: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise HelperError("STATE_INVALID", f"Invalid rollback state field: {key}")
        items.append(item)
    return tuple(items)


@dataclass(frozen=True)
class RollbackState:
    id: str
    base_commit: str
    target_commit: str
    scope: Literal["files", "all"]
    paths: tuple[str, ...]
    timeout_seconds: int
    started_at: int
    expires_at: int
    created_dirs: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "base_commit": self.base_commit,
            "target_commit": self.target_commit,
            "scope": self.scope,
            "paths": list(self.paths),
            "timeout_seconds": self.timeout_seconds,
            "started_at": self.started_at,
            "expires_at": self.expires_at,
            "created_dirs": list(self.created_dirs),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> RollbackState:
        scope_raw = _req_str(data, "scope")
        if scope_raw not in ("files", "all"):
            raise HelperError("STATE_INVALID", "Invalid rollback state scope")
        scope: Literal["files", "all"] = "all" if scope_raw == "all" else "files"
        return cls(
            id=_req_str(data, "id"),
            base_commit=_req_str(data, "base_commit"),
            target_commit=_req_str(data, "target_commit"),
            scope=scope,
            paths=_req_str_tuple(data, "paths"),
            timeout_seconds=_req_int(data, "timeout_seconds"),
            started_at=_req_int(data, "started_at"),
            expires_at=_req_int(data, "expires_at"),
            created_dirs=_req_str_tuple(data, "created_dirs", required=False),
        )


def _worktree_entry(root: Path, rel_path: str) -> tuple[str, bytes]:
    normalized = validate_rel_path(rel_path)
    base = root.resolve()
    current = base
    parts = normalized.split("/")
    for part in parts[:-1]:
        current = current / part
        try:
            current_stat = current.lstat()
        except FileNotFoundError:
            return ("missing", b"")
        except OSError:
            return ("other", b"")
        if stat.S_ISLNK(current_stat.st_mode):
            return ("other", b"")
        if not stat.S_ISDIR(current_stat.st_mode):
            return ("other", b"")
    target = current / parts[-1]
    try:
        target_stat = target.lstat()
    except FileNotFoundError:
        return ("missing", b"")
    except OSError:
        return ("other", b"")
    if stat.S_ISLNK(target_stat.st_mode):
        try:
            link_target = os.readlink(target)
        except OSError:
            return ("other", b"")
        return ("symlink", os.fsencode(link_target))
    if stat.S_ISREG(target_stat.st_mode):
        try:
            return ("file", target.read_bytes())
        except OSError:
            return ("other", b"")
    return ("other", b"")


def _copy_to_backup(root: Path, rel_path: str, files_dir: Path) -> None:
    kind, data = _worktree_entry(root, rel_path)
    if kind == "missing":
        return
    if kind == "other":
        raise HelperError("ROLLBACK_BACKUP_FAILED", f"Cannot safely back up {rel_path}")
    normalized = validate_rel_path(rel_path)
    destination = files_dir / normalized
    destination.parent.mkdir(parents=True, exist_ok=True)
    if kind == "symlink":
        if destination.exists() or destination.is_symlink():
            destination.unlink()
        os.symlink(os.fsdecode(data), destination)
    else:
        destination.write_bytes(data)


class RollbackManager:
    """Manage overlay-style temporary rollback state for one repository."""

    def __init__(
        self,
        git: GitRepo,
        etckeeper: EtckeeperRunner,
        etc_dir: Path,
        state_dir: Path,
        now: Callable[[], float] = time.time,
    ) -> None:
        self.git = git
        self.etckeeper = etckeeper
        self.etc_dir = etc_dir
        self.state_dir = state_dir
        self.now = now
        self.state_file = state_dir / "rollback.json"

    @contextmanager
    def _locked(self) -> Iterator[None]:
        self.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        lock_path = self.state_dir / "helper.lock"
        descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            yield
        finally:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
            finally:
                os.close(descriptor)

    def read_state(self) -> RollbackState | None:
        try:
            raw = self.state_file.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise HelperError(
                "STATE_INVALID", "Rollback state file is not valid JSON"
            ) from exc
        if not isinstance(data, dict):
            raise HelperError("STATE_INVALID", "Rollback state must be a JSON object")
        return RollbackState.from_dict(data)

    def _write_state(self, state: RollbackState) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        descriptor, temp_name = tempfile.mkstemp(
            prefix=".rollback-", dir=self.state_dir
        )
        temp_path = Path(temp_name)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(state.to_dict(), handle, sort_keys=True)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(temp_path, 0o600)
            os.replace(temp_path, self.state_file)
        except OSError as exc:
            try:
                temp_path.unlink()
            except FileNotFoundError:
                pass
            raise HelperError(
                "STATE_WRITE_FAILED",
                f"Failed to persist rollback state: {exc}",
            ) from exc
        except Exception:
            try:
                temp_path.unlink()
            except FileNotFoundError:
                pass
            raise

    def _clear_state(self) -> None:
        try:
            self.state_file.unlink()
        except FileNotFoundError:
            return

    def _metadata_ops_at(self, ref: str) -> list[MetadataOp]:
        entry = self.git.entry_at(ref, ".etckeeper")
        if entry is None or entry.kind != "file":
            return []
        try:
            text = self.git.blob_bytes(entry.sha).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise HelperError(
                "METADATA_INVALID", "Metadata file is not valid UTF-8"
            ) from exc
        return parse_etckeeper_metadata(text)

    def status(self) -> dict[str, object] | None:
        state = self.read_state()
        if state is None:
            return None
        server_now = int(self.now())
        remaining = max(0, state.expires_at - server_now)
        return {
            "id": state.id,
            "target_commit": state.target_commit,
            "target_short": state.target_commit[:7],
            "scope": state.scope,
            "paths": list(state.paths),
            "timeout_seconds": state.timeout_seconds,
            "started_at": state.started_at,
            "expires_at": state.expires_at,
            "remaining_seconds": remaining,
            "server_now": server_now,
        }

    def _restore_base_paths(
        self, state: RollbackState, base_ops: Sequence[MetadataOp]
    ) -> None:
        modes = {op.path for op in base_ops if op.kind == "chmod"}
        for path in state.paths:
            base_entry = self.git.entry_at(state.base_commit, path)
            if base_entry is None:
                delete_worktree_entry(self.etc_dir, path)
            else:
                restore_entry_from_ref(
                    self.git,
                    self.etc_dir,
                    path,
                    state.base_commit,
                    has_metadata=path in modes,
                )

    def _apply_base_metadata(
        self, state: RollbackState, base_ops: Sequence[MetadataOp]
    ) -> None:
        if state.scope == "all":
            apply_metadata(base_ops, self.etc_dir)
        else:
            apply_metadata(filter_metadata(base_ops, set(state.paths)), self.etc_dir)

    def _restore_base(
        self,
        state: RollbackState,
        base_ops: Sequence[MetadataOp],
    ) -> None:
        self._ensure_base_head(state)
        self._restore_base_paths(state, base_ops)
        if state.created_dirs:
            remove_empty_dirs(self.etc_dir, state.created_dirs)
        self._apply_base_metadata(state, base_ops)
        self._ensure_base_head(state)
        # Leave unrelated edits and newly visible untracked files in place.
        dirty = sorted(set(state.paths).intersection(self.git.dirty_paths()))
        if dirty:
            raise HelperError(
                "ROLLBACK_RESTORE_FAILED",
                "Rollback paths differ from the base commit",
                {"paths": dirty},
            )
        self._clear_state()

    def _ensure_base_head(self, state: RollbackState) -> None:
        if self.git.head_sha() != state.base_commit:
            raise HelperError(
                "ROLLBACK_RESTORE_FAILED",
                "HEAD changed during rollback. Refusing to overwrite the worktree.",
            )

    def start(
        self,
        target_ref: str,
        scope: str,
        paths: Sequence[str] | None,
        timeout_seconds: int,
    ) -> RollbackState:
        if scope not in ("files", "all"):
            raise HelperError(
                "INVALID_SCOPE", "Rollback scope must be 'files' or 'all'"
            )
        scope_value: Literal["files", "all"] = "all" if scope == "all" else "files"
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, int)
            or timeout_seconds < 60
            or timeout_seconds > 86400
        ):
            raise HelperError(
                "INVALID_TIMEOUT",
                "Rollback timeout must be between 60 and 86400 seconds",
            )
        with self._locked():
            if self.read_state() is not None:
                raise HelperError(
                    "ROLLBACK_ACTIVE",
                    "A temporary rollback is already active",
                )
            self.git.ensure_clean()
            base_commit = self.git.head_sha()
            target_commit = self.git.resolve_commit(target_ref)
            changed = self.git.changed_paths(base_commit, target_commit)
            changed_paths = {item.path for item in changed}
            if scope_value == "all":
                affected = tuple(sorted(changed_paths))
                if not affected:
                    raise HelperError(
                        "NO_CHANGES",
                        "Target commit does not differ from HEAD",
                    )
            else:
                if not paths or isinstance(paths, (str, bytes)):
                    raise HelperError(
                        "INVALID_REQUEST",
                        "Targeted rollback requires a list of paths",
                    )
                selected = {validate_rel_path(path) for path in paths}
                affected = tuple(sorted(selected & changed_paths))
                if not affected:
                    raise HelperError(
                        "NO_CHANGES",
                        "No selected tracked path differs as a tracked path",
                    )
            base_ops = self._metadata_ops_at(base_commit)
            target_ops = self._metadata_ops_at(target_commit)
            base_mkdirs = {op.path for op in base_ops if op.kind == "mkdir"}
            modes = {op.path for op in target_ops if op.kind == "chmod"}
            target_mkdirs = {op.path for op in target_ops if op.kind == "mkdir"}
            # Persist planned directory creations before applying metadata.
            # Failure cleanup may only remove directories absent at start.
            created_dirs: tuple[str, ...] = ()
            if scope_value == "all":
                created_dirs = tuple(
                    path
                    for path in sorted(target_mkdirs - base_mkdirs)
                    if _worktree_entry(self.etc_dir, path)[0] == "missing"
                )
            started_at = int(self.now())
            state = RollbackState(
                id=uuid.uuid4().hex,
                base_commit=base_commit,
                target_commit=target_commit,
                scope=scope_value,
                paths=affected,
                timeout_seconds=timeout_seconds,
                started_at=started_at,
                expires_at=started_at + timeout_seconds,
                created_dirs=created_dirs,
            )
            # Git status omits ignored files, including dangling symlinks.
            # Check the entire overlay before even the first write: failed-start
            # recovery would otherwise delete an existing target-only path.
            conflicts = self._compute_deviations(affected, base_commit)
            if conflicts:
                raise HelperError(
                    "TREE_DIRTY",
                    "Rollback paths differ from the base commit",
                    {"paths": conflicts},
                )
            self._write_state(state)
            try:
                for path in affected:
                    target_entry = self.git.entry_at(target_commit, path)
                    if target_entry is None:
                        delete_worktree_entry(self.etc_dir, path)
                    else:
                        restore_entry_from_ref(
                            self.git,
                            self.etc_dir,
                            path,
                            target_commit,
                            has_metadata=path in modes,
                        )
                if scope_value == "all":
                    base_only = sorted(base_mkdirs - target_mkdirs)
                    if base_only:
                        remove_empty_dirs(self.etc_dir, base_only)
                    created = apply_metadata(target_ops, self.etc_dir)
                else:
                    created = apply_metadata(
                        filter_metadata(target_ops, set(affected)),
                        self.etc_dir,
                    )
                if created:
                    state = replace(
                        state,
                        created_dirs=tuple(sorted(set(created) | set(created_dirs))),
                    )
                    self._write_state(state)
                return state
            except Exception as exc:
                try:
                    self._restore_base(state, base_ops)
                except Exception as restore_exc:
                    raise HelperError(
                        "ROLLBACK_APPLY_FAILED",
                        f"Rollback apply failed and restore also failed: {restore_exc}",
                        {"cause": str(exc)},
                    ) from restore_exc
                raise

    def _compute_deviations(self, paths: Sequence[str], ref: str) -> list[str]:
        deviations: list[str] = []
        for path in paths:
            entry = self.git.entry_at(ref, path)
            actual_kind, actual_data = _worktree_entry(self.etc_dir, path)
            if entry is None:
                if actual_kind != "missing":
                    deviations.append(path)
            elif actual_kind != entry.kind or actual_data != self.git.blob_bytes(
                entry.sha
            ):
                deviations.append(path)
        return deviations

    def _create_backup(self, state: RollbackState, deviations: Sequence[str]) -> str:
        recovery_root = self.state_dir / "recovery"
        recovery_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        base_name = f"{state.id}-{int(self.now())}"
        backup_dir = recovery_root / base_name
        suffix = 2
        while backup_dir.exists():
            backup_dir = recovery_root / f"{base_name}-{suffix}"
            suffix += 1
        backup_dir.mkdir(mode=0o700)
        patch = self.git.run_bytes(
            ["diff", "--binary", state.target_commit, "--", *deviations]
        )
        (backup_dir / "changes.patch").write_bytes(patch)
        files_dir = backup_dir / "files"
        for path in deviations:
            _copy_to_backup(self.etc_dir, path, files_dir)
        payload = {
            "paths": list(deviations),
            "created_at": int(self.now()),
        }
        (backup_dir / "recovery.json").write_text(
            json.dumps(payload, indent=2), encoding="utf-8"
        )
        return str(backup_dir)

    def _end_locked(self, state: RollbackState, *, force: bool) -> str | None:
        deviations = self._compute_deviations(state.paths, state.target_commit)
        backup_path: str | None = None
        if deviations:
            if not force:
                raise HelperError(
                    "ROLLBACK_DEVIATIONS",
                    "External changes were detected during rollback",
                    {"paths": deviations},
                )
            backup_path = self._create_backup(state, deviations)
        self._restore_base(state, self._metadata_ops_at(state.base_commit))
        return backup_path

    def end(self, *, force: bool = False) -> str | None:
        with self._locked():
            state = self.read_state()
            if state is None:
                raise HelperError("NO_ROLLBACK", "No temporary rollback is active")
            return self._end_locked(state, force=force)

    def _reap_locked(self) -> str | None:
        state = self.read_state()
        if state is None:
            return None
        if self.now() < state.expires_at:
            return None
        return self._end_locked(state, force=True)

    def reap(self) -> str | None:
        with self._locked():
            return self._reap_locked()

    def guard(self) -> str | None:
        with self._locked():
            self._reap_locked()
            if self.read_state() is None:
                return None
            return _GUARD_MESSAGE
