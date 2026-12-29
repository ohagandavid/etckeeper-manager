"""Git read/write primitives operating on the etckeeper repository."""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

from etckeeper_manager.helper.errors import HelperError
from etckeeper_manager.helper.paths import validate_ref, validate_rel_path

MAX_TEXT_BYTES = 1_048_576
MAX_DIFF_BYTES = 1_048_576

_INTERNAL_FILES = frozenset({".etckeeper", ".gitignore"})
_TAG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_SHA_RE = re.compile(r"^(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})$")
_SHA_BYTES_RE = re.compile(rb"^(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})$")
_TAG_SIGNATURE_RE = re.compile(rb"(?m)^-----BEGIN [A-Z0-9 ]*SIGNATURE-----\r?$")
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


@dataclass(frozen=True)
class WorktreeEntry:
    path: str
    mode: str
    kind: Literal["file", "symlink"]


@dataclass(frozen=True)
class LastCommit:
    sha: str
    short: str
    committed_at: str
    timestamp: int
    rank: int


@dataclass(frozen=True)
class CompactionResult:
    changed: bool
    combined_count: int
    rewritten_count: int
    branch: str
    old_head: str
    new_head: str
    combined_sha: str | None
    updated_tags: tuple[str, ...]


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
        env["GIT_LITERAL_PATHSPECS"] = "1"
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

    def _run_with_input(self, args: Sequence[str], data: bytes) -> bytes:
        try:
            completed = subprocess.run(
                [self.git_bin, *args],
                cwd=self.root,
                env=self._env(),
                input=data,
                capture_output=True,
                check=False,
            )
        except FileNotFoundError as exc:
            raise HelperError("GIT_UNAVAILABLE", "Git executable not found") from exc
        except OSError as exc:
            raise HelperError("GIT_FAILED", f"Failed to run git: {exc}") from exc
        if completed.returncode != 0:
            raise self._git_error(args, completed.returncode, completed.stderr)
        return completed.stdout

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

    def run_bytes(self, args: Sequence[str]) -> bytes:
        """Preserve arbitrary file bytes in recovery patches."""
        return self._run(args)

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

    def is_ignored(self, path: str) -> bool:
        """Check ignore rules even for a path that does not exist yet."""
        args = [
            "--no-literal-pathspecs",
            "check-ignore",
            "-q",
            "--",
            "./" + validate_rel_path(path),
        ]
        code, _, stderr = self._run_process(args)
        if code not in (0, 1):
            raise self._git_error(args, code, stderr)
        return code == 0

    def ignored_paths(self) -> list[str]:
        """List untracked files ignored by Git or etckeeper."""
        raw = self._run(
            ["ls-files", "--others", "--ignored", "--exclude-standard", "-z"]
        ).decode("utf-8", errors="replace")
        paths = {
            path for path in raw.split("\x00") if path and path not in _INTERNAL_FILES
        }
        return sorted(paths)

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

    def worktree_entries(self) -> list[WorktreeEntry]:
        """List current regular files and symlinks under the repository root.

        Ignored files are intentionally included so the workspace reflects the
        actual /etc contents; only repository metadata is hidden.
        """
        root = self.root.resolve()
        entries: list[WorktreeEntry] = []

        def visit(base_rel: str, directory: Path) -> None:
            try:
                items = list(os.scandir(directory))
            except OSError:
                return
            for item in items:
                rel = f"{base_rel}/{item.name}" if base_rel else item.name
                if item.name == ".git" or rel in _INTERNAL_FILES:
                    continue
                try:
                    if item.is_symlink():
                        entries.append(
                            WorktreeEntry(path=rel, mode="120000", kind="symlink")
                        )
                    elif item.is_dir(follow_symlinks=False):
                        visit(rel, Path(item.path))
                    elif item.is_file(follow_symlinks=False):
                        mode = (
                            "100755"
                            if item.stat(follow_symlinks=False).st_mode & 0o111
                            else "100644"
                        )
                        entries.append(WorktreeEntry(path=rel, mode=mode, kind="file"))
                except OSError:
                    continue

        visit("", root)
        entries.sort(key=lambda entry: entry.path)
        return entries

    def recent_tree_entries(self, limit: int = 3) -> dict[str, tuple[TreeEntry, str]]:
        """Return entries from the most recent commits with their first seen commit."""
        if limit < 1:
            return {}
        raw_shas = self.run_text(
            ["rev-list", "--first-parent", f"--max-count={limit}", "HEAD"]
        ).split()
        entries: dict[str, tuple[TreeEntry, str]] = {}
        for sha in raw_shas:
            for entry in self.tree_entries(sha):
                entries.setdefault(entry.path, (entry, sha))
        return entries

    def last_commits(self, paths: Iterable[str]) -> dict[str, LastCommit]:
        """Map each requested path to the newest commit that touched it."""
        targets = {path for path in paths if path}
        if not targets:
            return {}
        raw = self._run(
            [
                "log",
                "--first-parent",
                "--format=%H%x1f%h%x1f%ct%x1f%cI",
                "--raw",
                "-z",
                "--no-renames",
                "--",
                *sorted(targets),
            ]
        )
        result: dict[str, LastCommit] = {}
        rank = 0
        current: LastCommit | None = None
        tokens = raw.split(b"\x00")
        index = 0
        while index < len(tokens):
            token = tokens[index]
            index += 1
            if not token:
                continue
            parts = token.split(b"\x1f")
            if (
                len(parts) == 4
                and _SHA_BYTES_RE.fullmatch(parts[0])
                and parts[2].isdigit()
            ):
                try:
                    timestamp = int(parts[2])
                except ValueError:
                    continue
                current = LastCommit(
                    sha=parts[0].decode("ascii"),
                    short=parts[1].decode("utf-8", errors="replace"),
                    committed_at=parts[3].decode("utf-8", errors="replace"),
                    timestamp=timestamp,
                    rank=rank,
                )
                rank += 1
                continue
            if current is None:
                continue
            if token.startswith(b":") or token.startswith(b"\n:"):
                if index >= len(tokens):
                    break
                path_bytes = tokens[index]
                index += 1
                path = path_bytes.decode("utf-8", errors="replace")
                if path in targets and path not in result:
                    result[path] = current
        if not result:
            return result
        history = self.run_text(["rev-list", "--first-parent", "HEAD"]).split()
        ranks = {sha: index for index, sha in enumerate(history)}
        return {
            path: replace(mark, rank=ranks.get(mark.sha, mark.rank))
            for path, mark in result.items()
        }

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

    def _commit_parents(self, sha: str) -> list[str]:
        raw = self.run_text(["show", "-s", "--format=%P", self._validate_sha(sha)])
        return raw.split() if raw.strip() else []

    def _hash_object(self, object_type: str, data: bytes) -> str:
        raw = self._run_with_input(
            ["hash-object", "-t", object_type, "-w", "--stdin"], data
        )
        sha = raw.decode("ascii", errors="replace").strip()
        if not _SHA_RE.fullmatch(sha):
            raise HelperError("GIT_FAILED", "Git returned an invalid object id")
        return sha

    def _commit_raw(self, sha: str) -> bytes:
        return self._run(["cat-file", "commit", self._validate_sha(sha)])

    def _rewrite_commit(self, raw: bytes, new_parent: str) -> str:
        headers, separator, message = raw.partition(b"\n\n")
        lines = headers.split(b"\n") if headers else []
        new_lines: list[bytes] = []
        inserted_parent = False
        index = 0
        while index < len(lines):
            line = lines[index]
            if line.startswith(b"gpgsig"):
                index += 1
                while index < len(lines) and lines[index].startswith(b" "):
                    index += 1
                continue
            if line.startswith(b"parent "):
                index += 1
                continue
            new_lines.append(line)
            if line.startswith(b"tree ") and not inserted_parent:
                new_lines.append(b"parent " + new_parent.encode("ascii"))
                inserted_parent = True
            index += 1
        if not inserted_parent:
            raise HelperError("GIT_FAILED", "Commit object is missing a tree header")
        body = b"\n".join(new_lines)
        if separator:
            body += b"\n\n" + message
        return self._hash_object("commit", body)

    def _compaction_message(self, ancestors: Sequence[str]) -> str:
        count = len(ancestors)
        lines = [f"Compact history of {count} commits", "", "Combined commits:"]
        for sha in ancestors[:100]:
            subject = self.run_text(["show", "-s", "--format=%s", sha]).strip()
            lines.append(f"- {sha[:7]} {subject}")
        if count > 100:
            lines.append(f"- ... and {count - 100} more commits")
        return "\n".join(lines) + "\n"

    def _combined_root_commit(self, tree: str, oldest_sha: str, message: str) -> str:
        raw = self._commit_raw(oldest_sha)
        headers, _separator, _message = raw.partition(b"\n\n")
        header_lines = headers.split(b"\n")
        author = next(
            (line for line in header_lines if line.startswith(b"author ")), None
        )
        committer = next(
            (line for line in header_lines if line.startswith(b"committer ")), None
        )
        if author is None or committer is None:
            raise HelperError("GIT_FAILED", "Commit object is missing identity headers")
        data = (
            b"tree "
            + tree.encode("ascii")
            + b"\n"
            + author
            + b"\n"
            + committer
            + b"\n\n"
            + message.encode("utf-8")
        )
        return self._hash_object("commit", data)

    def _tag_updates(
        self, mapping: dict[str, str]
    ) -> tuple[list[tuple[str, str, str]], tuple[str, ...]]:
        raw = self.run_text(
            [
                "for-each-ref",
                "--format=%(refname)%09%(objecttype)%09%(objectname)%09%(*objectname)",
                "refs/tags",
            ]
        )
        updates: list[tuple[str, str, str]] = []
        names: list[str] = []
        for line in raw.splitlines():
            if not line:
                continue
            parts = line.split("\t")
            if len(parts) != 4:
                continue
            refname, object_type, object_sha, peeled_sha = parts
            if object_type == "commit":
                commit_sha = object_sha
            elif object_type == "tag":
                commit_sha = peeled_sha
            else:
                continue
            new_commit = mapping.get(commit_sha)
            if new_commit is None:
                continue
            if object_type == "commit":
                new_object = new_commit
            else:
                tag_raw = self._run(["cat-file", "tag", object_sha])
                tag_headers, separator, tag_message = tag_raw.partition(b"\n\n")
                tag_lines = tag_headers.split(b"\n")
                if not tag_lines or not tag_lines[0].startswith(b"object "):
                    raise HelperError(
                        "GIT_FAILED", "Annotated tag is missing an object header"
                    )
                tag_lines[0] = b"object " + new_commit.encode("ascii")
                signature = _TAG_SIGNATURE_RE.search(tag_message)
                if signature is not None:
                    tag_message = tag_message[: signature.start()].rstrip(b"\n") + b"\n"
                rewritten = b"\n".join(tag_lines)
                if separator:
                    rewritten += b"\n\n" + tag_message
                new_object = self._hash_object("tag", rewritten)
            updates.append((refname, new_object, object_sha))
            names.append(refname.removeprefix("refs/tags/"))
        return updates, tuple(sorted(names))

    def compact_history(self, target_ref: str) -> CompactionResult:
        """Combine all commits older than target into one root commit.

        The selected target commit and all of its descendants are replayed on
        top of the combined root commit with their trees, messages, authors
        and committer dates preserved. The working tree and index are left
        untouched because the resulting HEAD has the same tree.
        """
        shallow = self.run_text(["rev-parse", "--is-shallow-repository"]).strip()
        replacements = self.run_text(["for-each-ref", "--count=1", "refs/replace"])
        if shallow != "false" or replacements:
            raise HelperError(
                "UNSUPPORTED_HISTORY",
                "Compaction requires full history without replacement objects",
            )
        target_sha = self.resolve_commit(target_ref)
        branch = self.branch()
        if branch is None:
            raise HelperError(
                "DETACHED_HEAD",
                "Cannot compact history while HEAD is detached",
            )
        branch_ref = (
            self._run(["symbolic-ref", "--quiet", "HEAD"])
            .decode("utf-8", errors="replace")
            .strip()
        )
        if not branch_ref:
            raise HelperError(
                "DETACHED_HEAD",
                "Cannot compact history while HEAD is detached",
            )
        head_sha = self.head_sha()
        returncode, _stdout, _stderr = self._run_process(
            ["merge-base", "--is-ancestor", target_sha, head_sha]
        )
        if returncode != 0:
            raise HelperError(
                "INVALID_TARGET",
                "Selected commit is not an ancestor of the current branch",
            )
        if self.run_text(["rev-list", "--merges", head_sha]).split():
            raise HelperError(
                "MERGE_HISTORY",
                "Compaction requires linear history without merge commits",
            )
        other_refs = [
            line
            for line in self.run_text(
                [
                    "for-each-ref",
                    "--format=%(refname)",
                    "refs/heads",
                    "refs/remotes",
                    "refs/stash",
                ]
            ).splitlines()
            if line and line != branch_ref
        ]
        if other_refs:
            raise HelperError(
                "UNSUPPORTED_REFS",
                "Compaction requires a single local branch without "
                "remote-tracking refs or stashes",
            )
        target_parents = self._commit_parents(target_sha)
        if target_parents:
            old_ancestors = self.run_text(
                ["rev-list", "--reverse", target_parents[0]]
            ).split()
        else:
            old_ancestors = []
        combined_count = len(old_ancestors)
        if combined_count < 2:
            return CompactionResult(
                changed=False,
                combined_count=combined_count,
                rewritten_count=0,
                branch=branch,
                old_head=head_sha,
                new_head=head_sha,
                combined_sha=None,
                updated_tags=(),
            )
        tree = self.run_text(["rev-parse", f"{old_ancestors[-1]}^{{tree}}"]).strip()
        combined_sha = self._combined_root_commit(
            tree, old_ancestors[0], self._compaction_message(old_ancestors)
        )
        mapping = {sha: combined_sha for sha in old_ancestors}
        descendants = self.run_text(
            ["rev-list", "--reverse", f"{target_sha}..{head_sha}"]
        ).split()
        parent = combined_sha
        rewritten_count = 0
        for old_sha in [target_sha, *descendants]:
            rewritten = self._rewrite_commit(self._commit_raw(old_sha), parent)
            mapping[old_sha] = rewritten
            parent = rewritten
            rewritten_count += 1
        new_head = mapping[head_sha]
        tag_updates, updated_tags = self._tag_updates(mapping)
        # Keep original objects reachable even after reflog expiry. A conflicting
        # recovery ref must abort the whole transaction, never replace a backup.
        recovery = f"refs/etckeeper-manager/compaction/{head_sha}"
        transaction = [
            "start",
            f"create {recovery}/head {head_sha}",
            f"update {branch_ref} {new_head} {head_sha}",
        ]
        for refname, new_object, old_object in tag_updates:
            tag = refname.removeprefix("refs/tags/")
            transaction.append(f"create {recovery}/tags/{tag} {old_object}")
            transaction.append(f"update {refname} {new_object} {old_object}")
        transaction.extend(["prepare", "commit"])
        self._run_with_input(
            ["update-ref", "--stdin"],
            ("\n".join(transaction) + "\n").encode("utf-8"),
        )
        return CompactionResult(
            changed=True,
            combined_count=combined_count,
            rewritten_count=rewritten_count,
            branch=branch,
            old_head=head_sha,
            new_head=new_head,
            combined_sha=combined_sha,
            updated_tags=updated_tags,
        )
