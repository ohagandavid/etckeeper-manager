"""Git read/write primitives operating on the etckeeper repository."""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from etckeeper_manager.helper.errors import HelperError
from etckeeper_manager.helper.paths import validate_ref, validate_rel_path

MAX_TEXT_BYTES = 1_048_576
MAX_DIFF_BYTES = 1_048_576

_INTERNAL_FILES = frozenset({".etckeeper", ".gitignore"})
_TAG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_SHA_RE = re.compile(r"^(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})$")
_LOG_FORMAT = "%H%x1f%h%x1f%an%x1f%ae%x1f%aI%x1f%cI%x1f%s%x1f%b%x1f%D"


@dataclass(frozen=True)
class TreeEntry:
    path: str
    mode: str
    kind: Literal["file", "symlink"]
    sha: str


@dataclass(frozen=True)
class CommitInfo:
    sha: str
    short: str
    author_name: str
    author_email: str
    authored_at: str
    committed_at: str
    subject: str
    body: str
    tags: tuple[str, ...]


@dataclass(frozen=True)
class FileContent:
    path: str
    ref: str
    kind: Literal["file", "symlink", "binary", "missing"]
    content: str | None
    size: int
    mode: str | None
    editable: bool
    truncated: bool


@dataclass(frozen=True)
class ChangedPath:
    status: str
    path: str


def _parse_tags(decoration: str) -> tuple[str, ...]:
    tags: list[str] = []
    for part in decoration.split(", "):
        item = part.strip()
        if item.startswith("tag: "):
            tags.append(item[5:].strip())
    return tuple(sorted(tag for tag in tags if tag))


class GitRepo:
    """Thin, validated wrapper around git commands for one repository."""

    def __init__(self, root: Path, git_bin: str = "git") -> None:
        self.root = root
        self.git_bin = git_bin

    def _env(self) -> dict[str, str]:
        env = os.environ.copy()
        for key in (
            "GIT_DIR",
            "GIT_WORK_TREE",
            "GIT_INDEX_FILE",
            "GIT_OBJECT_DIRECTORY",
            "GIT_ALTERNATE_OBJECT_DIRECTORIES",
            "GIT_NAMESPACE",
            "GIT_CEILING_DIRECTORIES",
        ):
            env.pop(key, None)
        env["LC_ALL"] = "C"
        env["GIT_TERMINAL_PROMPT"] = "0"
        env["GIT_OPTIONAL_LOCKS"] = "0"
        return env

    def _git_error(
        self, args: Sequence[str], returncode: int, stderr: bytes
    ) -> HelperError:
        message = stderr.decode("utf-8", errors="replace").strip()
        if not message:
            message = f"git command failed with exit code {returncode}"
        return HelperError(
            "GIT_FAILED",
            message,
            {"args": list(args), "returncode": returncode},
        )

    def _run_process(self, args: Sequence[str]) -> tuple[int, bytes, bytes]:
        try:
            completed = subprocess.run(
                [self.git_bin, *args],
                cwd=self.root,
                env=self._env(),
                capture_output=True,
                check=False,
            )
        except FileNotFoundError as exc:
            raise HelperError("GIT_UNAVAILABLE", "Git executable not found") from exc
        except OSError as exc:
            raise HelperError("GIT_FAILED", f"Failed to run git: {exc}") from exc
        return completed.returncode, completed.stdout, completed.stderr

    def _run(self, args: Sequence[str]) -> bytes:
        returncode, stdout, stderr = self._run_process(args)
        if returncode != 0:
            raise self._git_error(args, returncode, stderr)
        return stdout

    def _run_bytes_limited(self, args: Sequence[str], limit: int) -> tuple[bytes, bool]:
        try:
            proc = subprocess.Popen(
                [self.git_bin, *args],
                cwd=self.root,
                env=self._env(),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            raise HelperError("GIT_UNAVAILABLE", "Git executable not found") from exc
        except OSError as exc:
            raise HelperError("GIT_FAILED", f"Failed to run git: {exc}") from exc
        assert proc.stdout is not None
        stdout = proc.stdout
        chunks: list[bytes] = []
        remaining = limit + 1
        truncated = False
        try:
            while remaining > 0:
                chunk = stdout.read(min(65536, remaining))
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
            if remaining == 0:
                truncated = True
                stdout.close()
                if proc.poll() is None:
                    proc.terminate()
        finally:
            if not stdout.closed:
                stdout.close()
        stderr = b""
        if proc.stderr is not None:
            stderr = proc.stderr.read()
            proc.stderr.close()
        returncode = proc.wait()
        data = b"".join(chunks)
        if truncated:
            return data[:limit], True
        if returncode != 0:
            raise self._git_error(args, returncode, stderr)
        return data, False

    def run_text(self, args: Sequence[str]) -> str:
        """Run git with argv args and return stdout decoded as UTF-8."""
        return self._run(args).decode("utf-8", errors="replace")

    def _validate_sha(self, sha: str) -> str:
        if not _SHA_RE.fullmatch(sha):
            raise HelperError("INVALID_REF", "Invalid object id")
        return sha

    def _validate_tag_name(self, name: str) -> str:
        if not _TAG_RE.fullmatch(name):
            raise HelperError("INVALID_TAG", "Invalid tag name")
        return name

    def resolve_commit(self, ref: str) -> str:
        """Resolve a ref to a commit SHA after validating it."""
        validated = validate_ref(ref)
        returncode, stdout, _stderr = self._run_process(
            ["rev-parse", "--verify", f"{validated}^{{commit}}"]
        )
        if returncode != 0:
            raise HelperError("REF_NOT_FOUND", f"Unknown commit reference: {ref}")
        sha = stdout.decode("ascii", errors="replace").strip()
        if not _SHA_RE.fullmatch(sha):
            raise HelperError("REF_NOT_FOUND", f"Unknown commit reference: {ref}")
        return sha

    def head_sha(self) -> str:
        return self.resolve_commit("HEAD")

    def head_commit(self) -> CommitInfo:
        commits = self.commits(limit=1)
        if not commits:
            raise HelperError("NO_COMMITS", "Repository has no commits")
        return commits[0]

    def branch(self) -> str | None:
        returncode, stdout, _stderr = self._run_process(
            ["symbolic-ref", "--quiet", "--short", "HEAD"]
        )
        if returncode != 0:
            return None
        name = stdout.decode("utf-8", errors="replace").strip()
        return name or None

    def dirty_paths(self) -> list[str]:
        raw = self._run(
            ["status", "--porcelain=v1", "-z", "--untracked-files=all"]
        ).decode("utf-8", errors="replace")
        entries = raw.split("\x00")
        paths: list[str] = []
        seen: set[str] = set()
        index = 0
        while index < len(entries):
            entry = entries[index]
            index += 1
            if not entry or len(entry) < 4:
                continue
            status = entry[:2]
            path = entry[3:]
            if path and path not in seen:
                seen.add(path)
                paths.append(path)
            if ("R" in status or "C" in status) and index < len(entries):
                other = entries[index]
                index += 1
                if other and other not in seen:
                    seen.add(other)
                    paths.append(other)
        return paths

    def ensure_clean(self) -> None:
        paths = self.dirty_paths()
        if paths:
            raise HelperError(
                "TREE_DIRTY",
                "Working tree is not clean",
                {"paths": paths},
            )

    def _parse_ls_tree(self, raw: bytes) -> list[TreeEntry]:
        entries: list[TreeEntry] = []
        for record in raw.split(b"\x00"):
            if not record:
                continue
            meta, separator, path_bytes = record.partition(b"\t")
            if not separator:
                continue
            parts = meta.decode("ascii", errors="replace").split()
            if len(parts) != 3:
                continue
            mode, obj_type, sha = parts
            if obj_type != "blob":
                continue
            path = path_bytes.decode("utf-8", errors="replace")
            kind: Literal["file", "symlink"] = "symlink" if mode == "120000" else "file"
            entries.append(TreeEntry(path=path, mode=mode, kind=kind, sha=sha))
        return entries

    def tree_entries(self, ref: str) -> list[TreeEntry]:
        sha = self.resolve_commit(ref)
        raw = self._run(["ls-tree", "-r", "-z", "--full-tree", sha])
        entries = [
            entry
            for entry in self._parse_ls_tree(raw)
            if entry.path not in _INTERNAL_FILES
        ]
        entries.sort(key=lambda entry: entry.path)
        return entries

    def entry_at(self, ref: str, path: str) -> TreeEntry | None:
        normalized = validate_rel_path(path)
        sha = self.resolve_commit(ref)
        raw = self._run(["ls-tree", "-r", "-z", "--full-tree", sha, "--", normalized])
        for entry in self._parse_ls_tree(raw):
            if entry.path == normalized:
                return entry
        return None

    def blob_bytes(self, sha: str) -> bytes:
        validated = self._validate_sha(sha)
        return self._run(["cat-file", "blob", validated])

    def _blob_size(self, sha: str) -> int:
        validated = self._validate_sha(sha)
        raw = self.run_text(["cat-file", "-s", validated]).strip()
        try:
            return int(raw)
        except ValueError as exc:
            raise HelperError(
                "GIT_FAILED", "Invalid blob size reported by git"
            ) from exc

    def commits(
        self,
        limit: int = 100,
        offset: int = 0,
        path: str | None = None,
    ) -> list[CommitInfo]:
        if limit < 0 or offset < 0:
            raise HelperError(
                "INVALID_REQUEST", "limit and offset must be non-negative"
            )
        args = [
            "log",
            f"--max-count={limit}",
            f"--skip={offset}",
            "--decorate=short",
            "-z",
            f"--format={_LOG_FORMAT}",
        ]
        if path is not None:
            args.extend(["--", validate_rel_path(path)])
        else:
            args.append("--")
        raw = self._run(args).decode("utf-8", errors="replace")
        result: list[CommitInfo] = []
        for record in raw.split("\x00"):
            if not record:
                continue
            fields = record.split("\x1f")
            if len(fields) < 9:
                continue
            (
                sha,
                short,
                author_name,
                author_email,
                authored_at,
                committed_at,
                subject,
                body,
                decoration,
            ) = fields[:9]
            result.append(
                CommitInfo(
                    sha=sha,
                    short=short,
                    author_name=author_name,
                    author_email=author_email,
                    authored_at=authored_at,
                    committed_at=committed_at,
                    subject=subject,
                    body=body.strip(),
                    tags=_parse_tags(decoration),
                )
            )
        return result

    def commit_timestamp(self, sha: str) -> int:
        resolved = self.resolve_commit(sha)
        raw = self.run_text(["show", "-s", "--format=%ct", resolved]).strip()
        try:
            return int(raw)
        except ValueError as exc:
            raise HelperError(
                "GIT_FAILED", "Invalid commit timestamp reported by git"
            ) from exc

    def file_content(self, path: str, ref: str) -> FileContent:
        normalized = validate_rel_path(path)
        resolved = self.resolve_commit(ref)
        entry = self.entry_at(resolved, normalized)
        if entry is None:
            return FileContent(
                path=normalized,
                ref=resolved,
                kind="missing",
                content=None,
                size=0,
                mode=None,
                editable=False,
                truncated=False,
            )
        if entry.kind == "symlink":
            data = self.blob_bytes(entry.sha)
            return FileContent(
                path=normalized,
                ref=resolved,
                kind="symlink",
                content=data.decode("utf-8", errors="replace"),
                size=len(data),
                mode=entry.mode,
                editable=False,
                truncated=False,
            )
        size = self._blob_size(entry.sha)
        if size > MAX_TEXT_BYTES:
            data, _ = self._run_bytes_limited(
                ["cat-file", "blob", entry.sha], MAX_TEXT_BYTES
            )
            truncated = True
        else:
            data = self.blob_bytes(entry.sha)
            truncated = False
        if b"\x00" in data:
            return FileContent(
                path=normalized,
                ref=resolved,
                kind="binary",
                content=None,
                size=size,
                mode=entry.mode,
                editable=False,
                truncated=truncated,
            )
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            if not truncated:
                return FileContent(
                    path=normalized,
                    ref=resolved,
                    kind="binary",
                    content=None,
                    size=size,
                    mode=entry.mode,
                    editable=False,
                    truncated=False,
                )
            text = data.decode("utf-8", errors="replace")
        editable = not truncated and size <= MAX_TEXT_BYTES
        return FileContent(
            path=normalized,
            ref=resolved,
            kind="file",
            content=text,
            size=size,
            mode=entry.mode,
            editable=editable,
            truncated=truncated,
        )

    def diff(
        self,
        from_ref: str,
        to_ref: str,
        path: str | None = None,
    ) -> tuple[str, bool]:
        from_sha = self.resolve_commit(from_ref)
        to_sha = self.resolve_commit(to_ref)
        args = [
            "diff",
            "--no-color",
            "--no-ext-diff",
            "--unified=3",
            from_sha,
            to_sha,
        ]
        if path is not None:
            args.extend(["--", validate_rel_path(path)])
        else:
            args.append("--")
        data, truncated = self._run_bytes_limited(args, MAX_DIFF_BYTES)
        return data.decode("utf-8", errors="replace"), truncated

    def changed_paths(self, from_ref: str, to_ref: str) -> list[ChangedPath]:
        from_sha = self.resolve_commit(from_ref)
        to_sha = self.resolve_commit(to_ref)
        raw = self._run(
            [
                "diff",
                "--name-status",
                "-z",
                "--no-renames",
                from_sha,
                to_sha,
                "--",
            ]
        ).decode("utf-8", errors="replace")
        parts = raw.split("\x00")
        result: list[ChangedPath] = []
        index = 0
        while index + 1 < len(parts):
            status = parts[index]
            path = parts[index + 1]
            index += 2
            if not status or not path:
                continue
            result.append(ChangedPath(status=status, path=path))
        return result

    def commit_message(self, sha: str) -> str:
        resolved = self.resolve_commit(sha)
        return self.run_text(["show", "-s", "--format=%B", resolved]).strip()

    def tag_exists(self, name: str) -> bool:
        validated = self._validate_tag_name(name)
        returncode, _stdout, _stderr = self._run_process(
            ["show-ref", "--verify", "--quiet", f"refs/tags/{validated}"]
        )
        return returncode == 0

    def create_tag(self, name: str, sha: str, message: str) -> None:
        validated_name = self._validate_tag_name(name)
        resolved = self.resolve_commit(sha)
        self._run(["tag", "-a", validated_name, "-m", message, resolved])
