"""Public and internal helper operation dispatch."""

from __future__ import annotations

import stat
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from etckeeper_manager.helper.config import (
    CHOICES,
    parse_etckeeper_config,
    update_etckeeper_config,
)
from etckeeper_manager.helper.errors import HelperError
from etckeeper_manager.helper.etckeeper import EtckeeperRunner
from etckeeper_manager.helper.files import (
    clear_staged_path,
    commit_change,
    edit_file,
    metadata_snapshot_for_commit,
    read_worktree_file,
    restore_file,
    restore_snapshot,
    write_bytes_atomic,
)
from etckeeper_manager.helper.git import (
    CommitInfo,
    FileContent,
    GitRepo,
)
from etckeeper_manager.helper.paths import validate_rel_path
from etckeeper_manager.helper.rollback import RollbackManager
from etckeeper_manager.helper.tagging import (
    AptTagger,
    apt_tag_enabled,
    set_apt_tag_enabled,
)

_MISSING = object()
_RAINBOW_COLOR_COUNT = 7
_RECENT_COMMIT_TREE_LIMIT = 3


def _is_tree_path_supported(path: str) -> bool:
    try:
        validate_rel_path(path)
    except HelperError:
        return False
    return True


@dataclass(frozen=True)
class HelperPaths:
    etc_dir: Path = Path("/etc")
    state_dir: Path = Path("/var/lib/etckeeper-manager")
    run_dir: Path = Path("/run/etckeeper-manager")
    git_bin: str = "git"
    etckeeper_bin: str = "etckeeper"

    @property
    def etckeeper_conf(self) -> Path:
        return self.etc_dir / "etckeeper" / "etckeeper.conf"


def _str_param(
    params: Mapping[str, object], key: str, default: object = _MISSING
) -> str:
    value = params.get(key, default)
    if value is _MISSING:
        raise HelperError("INVALID_REQUEST", f"Missing parameter: {key}")
    if not isinstance(value, str):
        raise HelperError("INVALID_REQUEST", f"Parameter {key} must be a string")
    return value


def _optional_str_param(params: Mapping[str, object], key: str) -> str | None:
    value = params.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise HelperError("INVALID_REQUEST", f"Parameter {key} must be a string")
    return value


def _int_param(
    params: Mapping[str, object], key: str, default: object = _MISSING
) -> int:
    value = params.get(key, default)
    if value is _MISSING:
        raise HelperError("INVALID_REQUEST", f"Missing parameter: {key}")
    if isinstance(value, bool) or not isinstance(value, int):
        raise HelperError("INVALID_REQUEST", f"Parameter {key} must be an integer")
    return value


def _bool_param(
    params: Mapping[str, object], key: str, default: object = _MISSING
) -> bool:
    value = params.get(key, default)
    if value is _MISSING:
        raise HelperError("INVALID_REQUEST", f"Missing parameter: {key}")
    if not isinstance(value, bool):
        raise HelperError("INVALID_REQUEST", f"Parameter {key} must be a boolean")
    return value


def _paths_param(params: Mapping[str, object]) -> list[str] | None:
    value = params.get("paths")
    if value is None:
        return None
    if not isinstance(value, (list, tuple)):
        raise HelperError(
            "INVALID_REQUEST", "Parameter paths must be a list of strings"
        )
    result: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise HelperError(
                "INVALID_REQUEST",
                "Parameter paths must be a list of strings",
            )
        result.append(item)
    return result


def _head_dict(commit: CommitInfo) -> dict[str, object]:
    return {
        "sha": commit.sha,
        "short": commit.short,
        "subject": commit.subject,
        "author_name": commit.author_name,
        "author_email": commit.author_email,
        "committed_at": commit.committed_at,
        "tags": list(commit.tags),
    }


def _commit_dict(commit: CommitInfo) -> dict[str, object]:
    return {
        "sha": commit.sha,
        "short": commit.short,
        "author_name": commit.author_name,
        "author_email": commit.author_email,
        "authored_at": commit.authored_at,
        "committed_at": commit.committed_at,
        "subject": commit.subject,
        "body": commit.body,
        "tags": list(commit.tags),
    }


def _file_content_dict(content: FileContent) -> dict[str, object]:
    return {
        "path": content.path,
        "ref": content.ref,
        "kind": content.kind,
        "content": content.content,
        "size": content.size,
        "mode": content.mode,
        "editable": content.editable,
        "truncated": content.truncated,
    }


class HelperService:
    """Owns helper lock/state and dispatches fixed operations."""

    def __init__(
        self,
        paths: HelperPaths,
        now: Callable[[], float] = time.time,
    ) -> None:
        self.paths = paths
        self.now = now
        self._lock = threading.RLock()
        self.git = GitRepo(paths.etc_dir, git_bin=paths.git_bin)
        self.etckeeper = EtckeeperRunner(paths.etc_dir, bin=paths.etckeeper_bin)
        self.rollback = RollbackManager(
            self.git,
            self.etckeeper,
            paths.etc_dir,
            paths.state_dir,
            now=now,
        )
        self.tagger = AptTagger(self.git, paths.state_dir, paths.run_dir)
        self._ops: dict[str, Callable[[Mapping[str, object]], dict[str, object]]] = {
            "status": self._op_status,
            "tree": self._op_tree,
            "commits": self._op_commits,
            "file_content": self._op_file_content,
            "edit_file": self._op_edit_file,
            "restore_file": self._op_restore_file,
            "compare": self._op_compare,
            "get_config": self._op_get_config,
            "update_config": self._op_update_config,
            "set_apt_tag": self._op_set_apt_tag,
            "rollback_start": self._op_rollback_start,
            "rollback_end": self._op_rollback_end,
            "compact": self._op_compact,
        }

    def _ensure_no_rollback(self) -> None:
        if self.rollback.read_state() is not None:
            raise HelperError(
                "ROLLBACK_ACTIVE",
                "A temporary rollback is active; finish or wait for "
                "timeout before making changes",
            )

    def handle(self, op: str, params: Mapping[str, object]) -> dict[str, object]:
        with self._lock:
            handler = self._ops.get(op)
            if handler is None:
                raise HelperError("UNKNOWN_OP", f"Unknown helper operation: {op}")
            if op != "rollback_end":
                self.rollback.reap()
            return handler(params)

    def _op_status(self, params: Mapping[str, object]) -> dict[str, object]:
        head: dict[str, object] | None
        try:
            self.git.resolve_commit("HEAD")
        except HelperError as exc:
            if exc.code != "REF_NOT_FOUND":
                raise
            head = None
        else:
            head = _head_dict(self.git.head_commit())
        return {
            "head": head,
            "branch": self.git.branch(),
            "dirty_paths": self.git.dirty_paths(),
            "rollback": self.rollback.status(),
            "apt_tag_enabled": apt_tag_enabled(self.paths.state_dir),
        }

    def _op_tree(self, params: Mapping[str, object]) -> dict[str, object]:
        ref = _str_param(params, "ref", "HEAD")
        resolved = self.git.resolve_commit(ref)
        if ref != "HEAD":
            entries = self.git.tree_entries(resolved)
            return {
                "ref": resolved,
                "paths": [
                    {
                        "path": entry.path,
                        "mode": entry.mode,
                        "kind": entry.kind,
                    }
                    for entry in entries
                ],
            }

        head_sha = self.git.head_sha()
        head_entries = {entry.path: entry for entry in self.git.tree_entries(head_sha)}
        dirty_paths = set(self.git.dirty_paths())
        ignored_paths = set(self.git.ignored_paths())
        worktree_entries = [
            entry
            for entry in self.git.worktree_entries()
            if _is_tree_path_supported(entry.path)
        ]
        recent_entries = {
            path: value
            for path, value in self.git.recent_tree_entries(
                _RECENT_COMMIT_TREE_LIMIT
            ).items()
            if _is_tree_path_supported(path)
        }
        current_paths = {entry.path for entry in worktree_entries}
        current_prefixes: set[str] = set()
        for path in current_paths:
            parts = path.split("/")
            for index in range(1, len(parts)):
                current_prefixes.add("/".join(parts[:index]))
        tracked_paths = [
            entry.path for entry in worktree_entries if entry.path in head_entries
        ]
        last_commits = self.git.last_commits(
            sorted(set(tracked_paths) | set(recent_entries))
        )
        paths: list[dict[str, object]] = []
        for entry in worktree_entries:
            if entry.path in head_entries:
                mark = last_commits.get(entry.path)
                last_commit: dict[str, object] | None = None
                color_index: int | None = None
                if mark is not None:
                    last_commit = {
                        "sha": mark.sha,
                        "short": mark.short,
                        "committed_at": mark.committed_at,
                    }
                modified = entry.path in dirty_paths
                if not modified and mark is not None:
                    color_index = mark.rank % _RAINBOW_COLOR_COUNT
                paths.append(
                    {
                        "path": entry.path,
                        "mode": entry.mode,
                        "kind": entry.kind,
                        "status": "modified" if modified else "committed",
                        "color_index": color_index,
                        "last_commit": last_commit,
                        "link_ref": None,
                    }
                )
            else:
                status = "ignored" if entry.path in ignored_paths else "uncommitted"
                paths.append(
                    {
                        "path": entry.path,
                        "mode": entry.mode,
                        "kind": entry.kind,
                        "status": status,
                        "color_index": None,
                        "last_commit": None,
                        "link_ref": None,
                    }
                )

        def shadowed_by_current(path: str) -> bool:
            if path in current_paths or path in current_prefixes:
                return True
            parts = path.split("/")
            return any(
                "/".join(parts[:index]) in current_paths
                for index in range(1, len(parts))
            )

        for path, (recent_entry, commit_sha) in recent_entries.items():
            if shadowed_by_current(path):
                continue
            paths.append(
                {
                    "path": path,
                    "mode": recent_entry.mode,
                    "kind": recent_entry.kind,
                    "status": "deleted",
                    "color_index": None,
                    "last_commit": None,
                    "link_ref": commit_sha,
                }
            )
        paths.sort(key=lambda item: str(item["path"]))
        return {"ref": resolved, "paths": paths}

    def _op_commits(self, params: Mapping[str, object]) -> dict[str, object]:
        limit = _int_param(params, "limit", 100)
        offset = _int_param(params, "offset", 0)
        if limit < 1:
            raise HelperError("INVALID_REQUEST", "limit must be positive")
        if offset < 0:
            raise HelperError("INVALID_REQUEST", "offset must be non-negative")
        path = _optional_str_param(params, "path")
        fetched = self.git.commits(limit=limit + 1, offset=offset, path=path)
        has_more = len(fetched) > limit
        commits = fetched[:limit]
        return {
            "commits": [_commit_dict(item) for item in commits],
            "has_more": has_more,
        }

    def _op_file_content(self, params: Mapping[str, object]) -> dict[str, object]:
        path = _str_param(params, "path")
        ref = _str_param(params, "ref", "HEAD")
        if ref != "HEAD":
            return _file_content_dict(self.git.file_content(path, ref))
        content = read_worktree_file(self.paths.etc_dir, path, ref="working-tree")
        if content.kind == "file" and not content.truncated:
            tracked = self.git.file_content(path, "HEAD")
            if (
                tracked.kind == "file"
                and tracked.editable
                and path not in self.git.dirty_paths()
            ):
                content = replace(content, editable=True)
        return _file_content_dict(content)

    def _op_edit_file(self, params: Mapping[str, object]) -> dict[str, object]:
        self._ensure_no_rollback()
        path = _str_param(params, "path")
        content = _str_param(params, "content")
        message = _str_param(params, "message")
        sha = edit_file(
            self.git,
            self.etckeeper,
            self.paths.etc_dir,
            path,
            content,
            message,
        )
        subject = self.git.head_commit().subject
        return {"sha": sha, "subject": subject}

    def _op_restore_file(self, params: Mapping[str, object]) -> dict[str, object]:
        self._ensure_no_rollback()
        path = _str_param(params, "path")
        source_ref = _str_param(params, "source_ref")
        message = _str_param(params, "message")
        sha = restore_file(
            self.git,
            self.etckeeper,
            self.paths.etc_dir,
            path,
            source_ref,
            message,
        )
        subject = self.git.head_commit().subject
        return {"sha": sha, "subject": subject}

    def _op_compare(self, params: Mapping[str, object]) -> dict[str, object]:
        path = validate_rel_path(_str_param(params, "path"))
        raw_commits = params.get("commits")
        if not isinstance(raw_commits, (list, tuple)):
            raise HelperError(
                "INVALID_REQUEST",
                "Parameter commits must be a list of references",
            )
        refs: list[str] = []
        for item in raw_commits:
            if not isinstance(item, str):
                raise HelperError(
                    "INVALID_REQUEST",
                    "Parameter commits must contain only strings",
                )
            refs.append(item)
        if len(refs) < 2:
            raise HelperError(
                "INVALID_REQUEST",
                "compare requires at least two commits",
            )
        resolved = [self.git.resolve_commit(ref) for ref in refs]
        ordered = sorted(resolved, key=self.git.commit_timestamp)
        oldest = ordered[0]
        newest = ordered[-1]
        combined_patch, combined_truncated = self.git.diff(oldest, newest, path)
        sections: list[dict[str, object]] = [
            {
                "kind": "combined",
                "from_ref": oldest,
                "to_ref": newest,
                "patch": combined_patch,
                "truncated": combined_truncated,
            }
        ]
        for index in range(len(ordered) - 1):
            from_sha = ordered[index]
            to_sha = ordered[index + 1]
            patch, truncated = self.git.diff(from_sha, to_sha, path)
            sections.append(
                {
                    "kind": "step",
                    "from_ref": from_sha,
                    "to_ref": to_sha,
                    "patch": patch,
                    "truncated": truncated,
                }
            )
        return {"path": path, "sections": sections}

    def _op_get_config(self, params: Mapping[str, object]) -> dict[str, object]:
        conf_path = self.paths.etckeeper_conf
        try:
            text = conf_path.read_text(encoding="utf-8")
        except FileNotFoundError as exc:
            raise HelperError(
                "CONFIG_NOT_FOUND",
                f"Configuration file not found: {conf_path}",
            ) from exc
        except OSError as exc:
            raise HelperError(
                "CONFIG_READ_FAILED",
                f"Failed to read configuration: {exc}",
            ) from exc
        fields = parse_etckeeper_config(text)
        return {
            "fields": fields,
            "choices": {key: list(values) for key, values in CHOICES.items()},
            "readonly": {"VCS": "git"},
        }

    def _op_update_config(self, params: Mapping[str, object]) -> dict[str, object]:
        self._ensure_no_rollback()
        raw_values = params.get("values")
        if not isinstance(raw_values, Mapping):
            raise HelperError("INVALID_REQUEST", "Parameter values must be an object")
        self.git.ensure_clean()
        conf_path = self.paths.etckeeper_conf
        try:
            original_bytes = conf_path.read_bytes()
            original_stat = conf_path.stat()
        except FileNotFoundError as exc:
            raise HelperError(
                "CONFIG_NOT_FOUND",
                f"Configuration file not found: {conf_path}",
            ) from exc
        except OSError as exc:
            raise HelperError(
                "CONFIG_READ_FAILED",
                f"Failed to read configuration: {exc}",
            ) from exc
        try:
            original_text = original_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise HelperError(
                "CONFIG_INVALID",
                "Configuration file is not valid UTF-8",
            ) from exc
        updated_text = update_etckeeper_config(original_text, raw_values)
        if updated_text == original_text:
            return {"changed": False, "sha": None}
        rel_path = "etckeeper/etckeeper.conf"
        before = self.git.head_sha()
        if self.git.entry_at(before, rel_path) is None:
            raise HelperError("INVALID_PATH", "Configuration must be tracked")
        metadata_snapshot = metadata_snapshot_for_commit(self.paths.etc_dir)
        mode = stat.S_IMODE(original_stat.st_mode)
        write_bytes_atomic(
            self.paths.etc_dir,
            rel_path,
            updated_text.encode("utf-8"),
            mode=mode,
            uid=original_stat.st_uid,
            gid=original_stat.st_gid,
        )
        try:
            sha = commit_change(
                self.git,
                self.etckeeper,
                "Update etckeeper configuration via etckeeper-manager",
                before,
                rel_path,
            )
        except Exception:
            if self.git.head_sha() != before:
                raise
            write_bytes_atomic(
                self.paths.etc_dir,
                rel_path,
                original_bytes,
                mode=mode,
                uid=original_stat.st_uid,
                gid=original_stat.st_gid,
            )
            restore_snapshot(self.paths.etc_dir, ".etckeeper", metadata_snapshot)
            clear_staged_path(self.git, rel_path)
            clear_staged_path(self.git, ".etckeeper")
            raise
        return {"changed": True, "sha": sha}

    def _op_set_apt_tag(self, params: Mapping[str, object]) -> dict[str, object]:
        enabled = _bool_param(params, "enabled")
        set_apt_tag_enabled(self.paths.state_dir, enabled)
        return {"enabled": enabled}

    def _op_rollback_start(self, params: Mapping[str, object]) -> dict[str, object]:
        self._ensure_no_rollback()
        target_ref = _str_param(params, "target_ref")
        scope = _str_param(params, "scope")
        paths = _paths_param(params)
        timeout_seconds = _int_param(params, "timeout_seconds")
        self.rollback.start(target_ref, scope, paths, timeout_seconds)
        status = self.rollback.status()
        if status is None:
            raise HelperError(
                "ROLLBACK_FAILED",
                "Rollback state was not persisted",
            )
        return {"rollback": status}

    def _op_rollback_end(self, params: Mapping[str, object]) -> dict[str, object]:
        force = _bool_param(params, "force", False)
        backup_path = self.rollback.end(force=force)
        return {"backup_path": backup_path}

    def _op_compact(self, params: Mapping[str, object]) -> dict[str, object]:
        self._ensure_no_rollback()
        target_ref = _str_param(params, "target_ref")
        self.git.ensure_clean()
        result = self.git.compact_history(target_ref)
        return {
            "changed": result.changed,
            "combined_count": result.combined_count,
            "rewritten_count": result.rewritten_count,
            "branch": result.branch,
            "old_head": result.old_head,
            "new_head": result.new_head,
            "combined_sha": result.combined_sha,
            "updated_tags": list(result.updated_tags),
        }

    def reap(self) -> str | None:
        return self.rollback.reap()

    def guard_commit(self) -> str | None:
        return self.rollback.guard()

    def guard_apt(self) -> str | None:
        return self.rollback.guard()

    def apt_pre(self) -> None:
        self.rollback.reap()
        if self.rollback.read_state() is None:
            self.tagger.record_head()

    def apt_post(self) -> str | None:
        self.rollback.reap()
        if self.rollback.read_state() is not None:
            return None
        return self.tagger.tag_after_run()
