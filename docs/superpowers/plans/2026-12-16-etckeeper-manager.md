# Etckeeper Manager Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a LAN-accessible, single-admin web interface for inspecting, editing, restoring, configuring, tagging, and temporarily rolling back the Git-backed etckeeper repository in `/etc`.

**Architecture:** An unprivileged FastAPI/Jinja2/HTMX app talks to a stdlib-only root-owned helper through a no-argument `sudo -n` allowlist and a JSON stdin/stdout protocol. The helper owns all Git/etckeeper access, validated file operations, temporary-rollback state, timeout reaping, and apt tagging hooks; the app owns login, CSRF, rendering, and UI actions.

**Tech Stack:** Python 3.12 app / Python 3.11-compatible stdlib helper, FastAPI, Jinja2, HTMX, Pydantic, pytest, HTTPX, Ruff, mypy strict, uv, systemd, shell hooks.

**Spec:** `docs/superpowers/specs/2026-12-16-etckeeper-manager-design.md`

## Global Constraints

- Python `>=3.12` for the app; helper code must run on the root-owned system Python 3.11 and use only the standard library. Avoid Python 3.12-only syntax in `src/etckeeper_manager/helper/`.
- uv-managed `src/` layout; package name `etckeeper_manager`; CLI script `etckeeper-manager`.
- Ruff rules `E, F, I, UP, B`, `line-length = 88`, `target-version = "py312"`.
- mypy `strict = true`, `files = ["src"]`.
- pytest `testpaths = ["tests"]`, `python_files = ["test_*.py"]`, `asyncio_mode = "auto"`.
- No SQLAlchemy/Alembic/SQL database; remove the starter Item CRUD stack and migrations.
- App never accesses `/etc`, `/etc/.git`, `/etc/.etckeeper`, or etckeeper config directly; all such operations cross `HelperClient.call`.
- Helper never uses a shell, never accepts arbitrary Git commands, and never changes `/etc/.git` or `/etc/.etckeeper` permissions.
- Root helper path: `/usr/local/libexec/etckeeper-manager-helper`; app service user: `etckeeper-manager`.
- Path validation: relative to `/etc`, no leading `/`, no `..`, no `.git` component; refs validated before use and never start with `-`.
- Rollback timeout range is 60–86400 seconds (1–1440 minutes); default 900 seconds (15 minutes). Deadline is an absolute UTC epoch persisted across restarts.
- Edit/restore/config changes require a clean tree and commit only through `etckeeper commit`; commit identity is `etckeeper-manager <etckeeper-manager@hostname>`.
- Work identically in English; never claim tests pass without running them.

## Review Focus

- Expired rollback must reap/restore before an apt pre-install or etckeeper commit guard allows the operation, including after a fresh process/reboot. Tested in Tasks 6 and 8.
- External tracked/untracked changes made while a rollback is active must be backed up and reported, never silently lost. Tested in Task 6.
- Traversal/option/shell injection through paths, refs, commit messages, or `etckeeper.conf` values must be rejected. Tested in Tasks 2, 5, and 8.
- Dirty trees and commit failures during edit/restore/config update must leave the original file state intact and create no partial commit. Tested in Tasks 4 and 8.
- A file deleted in `HEAD` must remain browsable via an older selected commit tree and restorable with a new commit. Tested in Tasks 4 and 10.

---

## File Structure

```text
src/etckeeper_manager/
├── __init__.py                 # re-exports create_app, main
├── main.py                     # FastAPI factory, session middleware, router wiring, uvicorn entry
├── core/
│   ├── config.py               # Settings + TOML loader
│   └── auth.py                 # scrypt hashing/verification, CSRF token generation
├── helper/                     # stdlib-only, Python 3.11 compatible
│   ├── __init__.py
│   ├── errors.py               # HelperError
│   ├── paths.py                # rel path + ref validation
│   ├── git.py                  # GitRepo read/write primitives
│   ├── metadata.py             # .etckeeper metadata parse/apply
│   ├── etckeeper.py            # EtckeeperRunner.commit
│   ├── files.py                # atomic write, restore/edit file operations
│   ├── config.py               # etckeeper.conf parse/validate/update
│   ├── rollback.py             # RollbackManager state machine
│   ├── tagging.py              # apt tag toggle/head/tag logic
│   ├── service.py              # HelperPaths + HelperService public/internal operations
│   └── cli.py                  # root entrypoint: JSON protocol + internal hook commands
├── helper_client.py            # HelperClient Protocol + SudoHelperClient
└── web/
    ├── __init__.py
    ├── deps.py                 # auth/CSRF dependencies, template helpers
    ├── diff.py                 # unified diff parser
    ├── tree.py                 # nested tree builder
    ├── routes/
    │   ├── __init__.py
    │   ├── auth.py             # /login, /logout
    │   ├── workspace.py        # /, /files/*, /diff, /rollback/*, /partials/*
    │   └── settings.py         # /settings, /settings/etckeeper, /settings/apt-tag
    ├── templates/              # base, login, workspace, settings, partials/*
    └── static/                 # style.css, app.js, htmx.min.js
packaging/
├── hooks/                      # 4 etckeeper hook scripts
└── systemd/                    # app service, rollback service + timer
scripts/install.py              # one-time root installer
tests/
├── support.py                  # temp git repo + stub etckeeper helpers
├── fakes.py                    # FakeHelper
├── conftest.py                 # app/client/login fixtures
├── unit/                       # helper, core, diff, tree, installer tests
└── integration/                # HTTP/UI tests with FakeHelper
```

---

### Task 1: Project reset, settings, and password primitives

**Files:**
- Modify: `pyproject.toml`
- Delete: `src/python_starter/`, `migrations/`, `alembic.ini`, old files under `tests/`
- Create: `src/etckeeper_manager/__init__.py`, `src/etckeeper_manager/core/__init__.py`, `src/etckeeper_manager/core/config.py`, `src/etckeeper_manager/core/auth.py`
- Test: `tests/unit/test_config.py`, `tests/unit/test_auth.py`

**Interfaces:**
- Produces: `class Settings(BaseModel)`: `app_name: str = "Etckeeper Manager"`, `admin_username: str = "admin"`, `admin_password_hash: str = ""`, `session_secret: str = "dev-insecure-session-secret"`, `host: str = "0.0.0.0"`, `port: int = 8080`, `cookie_secure: bool = False`, `session_max_age_seconds: int = 43200`, `helper_command: str = "/usr/local/libexec/etckeeper-manager-helper"`, `model_config = ConfigDict(frozen=True)`.
- Produces: `load_settings(config_path: Path | None = None) -> Settings` — if path is `None`, use `Path(os.environ.get("ETCKEEPER_MANAGER_CONFIG", "/etc/etckeeper-manager/config.toml"))`; if it exists, read TOML keys `admin.username`, `admin.password_hash`, `app.session_secret`, `app.host`, `app.port`, `app.cookie_secure`, `app.session_max_age_seconds`; missing file returns defaults.
- Produces: `hash_password(password: str) -> str` returning `scrypt$<n>$<r>$<p>$<salt_hex>$<hash_hex>` with `n=16384`, `r=8`, `p=1`, `dklen=32`, random 16-byte salt.
- Produces: `verify_password(password: str, encoded: str) -> bool` using `hmac.compare_digest`; malformed encodings return `False`.
- Produces: `new_csrf_token() -> str` returning `secrets.token_urlsafe(32)`.

- [ ] **Step 1: Write failing tests**

`tests/unit/test_config.py`:

```python
from pathlib import Path
from etckeeper_manager.core.config import Settings, load_settings


def test_load_settings_from_toml(tmp_path: Path) -> None:
    config = tmp_path / "config.toml"
    config.write_text(
        '[admin]\nusername = "boss"\npassword_hash = "scrypt$1$2$3$aa$bb"\n'
        '[app]\nsession_secret = "sekret"\nhost = "127.0.0.1"\nport = 9090\n'
        'cookie_secure = true\nsession_max_age_seconds = 60\n'
    )
    s = load_settings(config)
    assert s.admin_username == "boss"
    assert s.admin_password_hash == "scrypt$1$2$3$aa$bb"
    assert (s.host, s.port, s.cookie_secure, s.session_max_age_seconds) == (
        "127.0.0.1", 9090, True, 60
    )


def test_load_settings_env_path_and_missing_file(monkeypatch, tmp_path: Path) -> None:
    missing = tmp_path / "missing.toml"
    monkeypatch.setenv("ETCKEEPER_MANAGER_CONFIG", str(missing))
    assert load_settings().app_name == "Etckeeper Manager"


def test_settings_defaults() -> None:
    s = Settings()
    assert s.host == "0.0.0.0"
    assert s.port == 8080
```

`tests/unit/test_auth.py`:

```python
from etckeeper_manager.core.auth import hash_password, new_csrf_token, verify_password


def test_password_roundtrip() -> None:
    encoded = hash_password("correct horse battery staple")
    assert encoded.startswith("scrypt$16384$8$1$")
    assert verify_password("correct horse battery staple", encoded)
    assert not verify_password("wrong", encoded)


def test_verify_rejects_malformed() -> None:
    assert verify_password("x", "not-a-hash") is False
    assert verify_password("x", "scrypt$bad") is False


def test_csrf_token_is_urlsafe_and_long() -> None:
    token = new_csrf_token()
    assert token != new_csrf_token()
    assert len(token) >= 40
```

- [ ] **Step 2: Replace starter packaging and verify failure**

Update `pyproject.toml`: name `etckeeper-manager`, description, script
`etckeeper-manager = "etckeeper_manager.main:main"`, dependencies
`fastapi[standard]>=0.168.1`, `httpx>=0.29.0`, `itsdangerous>=2.2.0`,
`jinja2>=3.1.6`, `pydantic>=2.14.4`, `python-multipart>=0.0.20`,
`uvicorn[standard]>=0.57.0`; dev dependencies only `mypy>=2.4.1`,
`pytest>=9.2.0`, `pytest-asyncio>=1.2.0`, `ruff>=0.17.7`. Remove DB/Alembic/
playwright/hypothesis/pytest-cov/httpx-run extras and pydantic-settings.
Delete `src/python_starter/`, `migrations/`, `alembic.ini`, and the old
`tests/` files. Run:

```bash
uv lock && uv sync
uv run pytest tests/unit/test_config.py tests/unit/test_auth.py -v
```

Expected: `ModuleNotFoundError: No module named 'etckeeper_manager'`.

- [ ] **Step 3: Implement settings and auth primitives**

Create the package files. `__init__.py` stays minimal until Task 9 (do not
import `main` yet). Use `tomllib`, `hashlib.scrypt`, `hmac.compare_digest`,
`secrets`. `load_settings` catches no invalid TOML (let parse errors raise at
startup).

- [ ] **Step 4: Run tests and static checks**

Run: `uv run pytest tests/unit/test_config.py tests/unit/test_auth.py -v` — expected 6 passed.
Run: `uv run ruff check . && uv run mypy` — expected clean.

- [ ] **Step 5: Commit**

```bash
git add pyproject.toml uv.lock src/etckeeper_manager tests/unit/test_config.py tests/unit/test_auth.py
git commit -m "reset project and add settings/auth primitives"
```

---

### Task 2: Helper errors, validation, Git read model, and sudo client

**Files:**
- Create: `src/etckeeper_manager/helper/__init__.py`, `helper/errors.py`, `helper/paths.py`, `helper/git.py`, `src/etckeeper_manager/helper_client.py`, `tests/support.py`
- Test: `tests/unit/test_helper_paths.py`, `tests/unit/test_helper_git.py`, `tests/unit/test_helper_client.py`

**Interfaces:**
- Produces: `class HelperError(Exception)` with `__init__(self, code: str, message: str, details: dict[str, object] | None = None)`, attributes `code`, `message`, `details` (`details` defaults `{}`).
- Produces: `validate_rel_path(path: str) -> str` — returns normalized POSIX path; rejects empty, absolute, `.`/`..` segments, any `.git` segment, NUL/newline.
- Produces: `validate_ref(ref: str) -> str` — accepts `HEAD`, 4–64 hex chars, or names matching `^[A-Za-z0-9][A-Za-z0-9._/@+^~-]*$` with no `..`, `@{`, trailing `.` or `.lock`; never starts with `-`.
- Produces dataclasses: `TreeEntry(path, mode, kind, sha)`, `CommitInfo(sha, short, author_name, author_email, authored_at, committed_at, subject, body, tags)`, `FileContent(path, ref, kind, content, size, mode, editable, truncated)`, `ChangedPath(status, path)`. `kind` for `TreeEntry` is `"file"|"symlink"`; `FileContent.kind` is `"file"|"symlink"|"binary"|"missing"`.
- Produces constants `MAX_TEXT_BYTES = 1_048_576`, `MAX_DIFF_BYTES = 1_048_576`.
- Produces `class GitRepo(root: Path, git_bin: str = "git")` methods: `run_text(args: Sequence[str]) -> str`, `head_sha() -> str`, `head_commit() -> CommitInfo`, `resolve_commit(ref: str) -> str`, `branch() -> str | None`, `dirty_paths() -> list[str]`, `ensure_clean() -> None` (raises `HelperError("TREE_DIRTY", ..., {"paths": [...]})`), `tree_entries(ref: str) -> list[TreeEntry]` (filters `.etckeeper` and `.gitignore`), `entry_at(ref: str, path: str) -> TreeEntry | None`, `blob_bytes(sha: str) -> bytes`, `commits(limit: int = 100, offset: int = 0, path: str | None = None) -> list[CommitInfo]`, `commit_timestamp(sha: str) -> int`, `file_content(path: str, ref: str) -> FileContent`, `diff(from_ref: str, to_ref: str, path: str | None = None) -> tuple[str, bool]`, `changed_paths(from_ref: str, to_ref: str) -> list[ChangedPath]`, `commit_message(sha: str) -> str`, `tag_exists(name: str) -> bool`, `create_tag(name: str, sha: str, message: str) -> None`.
- Produces `class HelperClient(Protocol)` with `call(self, op: str, params: Mapping[str, object] | None = None) -> dict[str, object]`.
- Produces `class HelperUnavailableError(Exception)` and `class SudoHelperClient(command: str = "/usr/local/libexec/etckeeper-manager-helper", timeout: float = 30.0, runner: Callable[[list[str], str, float], subprocess.CompletedProcess[str]] | None = None)` implementing `HelperClient`.
- Test support `tests/support.py`: `init_repo(path: Path) -> Path` (git init, set local user/email, no commit), `git(repo: Path, *args: str) -> str`, `make_stub_etckeeper(path: Path) -> Path` (executable shell script: fails if `STUB_ETCKEEPER_FAIL=1`, else `git add --all && git commit -m "$2"`).

- [ ] **Step 1: Write failing tests**

`tests/unit/test_helper_paths.py`:

```python
import pytest
from etckeeper_manager.helper.paths import validate_ref, validate_rel_path


@pytest.mark.parametrize("path", ["ssh/sshd_config", "a b/c", ".hidden"])
def test_valid_paths(path: str) -> None:
    assert validate_rel_path(path) == path


@pytest.mark.parametrize("path", ["", "/etc/passwd", "../x", "a/../b", ".git/config", "a/.git", "x\ny"])
def test_invalid_paths(path: str) -> None:
    with pytest.raises(Exception):
        validate_rel_path(path)


@pytest.mark.parametrize("ref", ["HEAD", "HEAD~1", "HEAD^2", "main", "v1.2", "a" * 40])
def test_valid_refs(ref: str) -> None:
    assert validate_ref(ref) == ref


@pytest.mark.parametrize("ref", ["", "-x", "--output=/tmp/x", "a..b", "a@{1}", "a.lock", "a/b c"])
def test_invalid_refs(ref: str) -> None:
    with pytest.raises(Exception):
        validate_ref(ref)
```

`tests/unit/test_helper_git.py`:

```python
from pathlib import Path
import pytest
from etckeeper_manager.helper.errors import HelperError
from etckeeper_manager.helper.git import GitRepo
from tests.support import git, init_repo


def test_tree_commits_and_tags(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "etc")
    (repo / "ssh").mkdir()
    (repo / "ssh" / "sshd_config").write_text("Port 22\n")
    (repo / "link").symlink_to("ssh/sshd_config")
    (repo / ".etckeeper").write_text("internal\n")
    (repo / ".gitignore").write_text("*.swp\n")
    git(repo, "add", "--all")
    git(repo, "commit", "-m", "first")
    git(repo, "tag", "-a", "apt-20261216-021500", "-m", "apt run")
    g = GitRepo(repo)
    entries = g.tree_entries("HEAD")
    assert [e.path for e in entries] == ["link", "ssh/sshd_config"]
    kinds = {e.path: e.kind for e in entries}
    assert kinds["link"] == "symlink" and kinds["ssh/sshd_config"] == "file"
    commits = g.commits()
    assert commits[0].subject == "first"
    assert commits[0].tags == ("apt-20261216-021500",)


def test_dirty_and_clean(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "etc")
    (repo / "a").write_text("one\n")
    git(repo, "add", "--all"); git(repo, "commit", "-m", "one")
    g = GitRepo(repo)
    g.ensure_clean()
    (repo / "a").write_text("two\n")
    (repo / "new").write_text("x\n")
    with pytest.raises(HelperError) as exc:
        g.ensure_clean()
    assert exc.value.code == "TREE_DIRTY"
    assert set(exc.value.details["paths"]) == {"a", "new"}


def test_file_content_and_diff_limits(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "etc")
    (repo / "bin").write_bytes(b"\x00\x01")
    (repo / "link").symlink_to("bin")
    (repo / "text").write_text("old\n")
    git(repo, "add", "--all"); git(repo, "commit", "-m", "base")
    ch = (repo / "text"); ch.write_text("new\n")
    git(repo, "add", "--all"); git(repo, "commit", "-m", "change")
    g = GitRepo(repo)
    assert g.file_content("bin", "HEAD").kind == "binary"
    assert g.file_content("link", "HEAD").kind == "symlink"
    assert g.file_content("text", "HEAD").editable is True
    patch, truncated = g.diff("HEAD~1", "HEAD", "text")
    assert "-old" in patch and "+new" in patch and not truncated
```

`tests/unit/test_helper_client.py`:

```python
import json, subprocess
import pytest
from etckeeper_manager.helper.errors import HelperError
from etckeeper_manager.helper_client import SudoHelperClient


def test_client_parses_success_and_error() -> None:
    def ok(args, text, timeout):
        assert args[0:2] == ["sudo", "-n"]
        return subprocess.CompletedProcess(args, 0, json.dumps({"ok": True, "data": {"x": 1}}), "")
    assert SudoHelperClient(runner=ok).call("status") == {"x": 1}

    def bad(args, text, timeout):
        payload = {"ok": False, "error": {"code": "NOPE", "message": "no", "details": {}}}
        return subprocess.CompletedProcess(args, 0, json.dumps(payload), "")
    with pytest.raises(HelperError) as exc:
        SudoHelperClient(runner=bad).call("status")
    assert exc.value.code == "NOPE"
```

- [ ] **Step 2: Run tests to verify failure**

Run: `uv run pytest tests/unit/test_helper_paths.py tests/unit/test_helper_git.py tests/unit/test_helper_client.py -v`
Expected: `ModuleNotFoundError` for helper modules.

- [ ] **Step 3: Implement helper foundation and client**

Implement validation strictly. Run git with argv lists and sanitized env
(`LC_ALL=C`, `GIT_TERMINAL_PROMPT=0`). `dirty_paths` parses
`git status --porcelain=v1 -z --untracked-files=all`. `tree_entries` parses
`git ls-tree -r -z --full-tree <ref>`, filters internal files, maps mode
`120000` to symlink. `file_content` caps reads at `MAX_TEXT_BYTES`, detects
binary with NUL/invalid UTF-8, symlinks store target text and `editable=False`.
`diff` uses `git diff --no-color --no-ext-diff --unified=3`, limits output to
`MAX_DIFF_BYTES` and reports truncation. `SudoHelperClient` sends JSON
`{"op": op, "params": dict(params or {})}` on stdin with no helper args; raises
`HelperUnavailableError` on timeout/missing sudo/nonzero exit/malformed JSON;
raises `HelperError` on `ok: false`.

- [ ] **Step 4: Run tests and checks**

Run: `uv run pytest tests/unit/test_helper_paths.py tests/unit/test_helper_git.py tests/unit/test_helper_client.py -v` — expected all passed.
Run: `uv run ruff check . && uv run mypy` — expected clean.

- [ ] **Step 5: Commit**

```bash
git add src/etckeeper_manager/helper src/etckeeper_manager/helper_client.py tests/support.py tests/unit/test_helper_paths.py tests/unit/test_helper_git.py tests/unit/test_helper_client.py
git commit -m "add helper git read model and sudo client"
```

---

### Task 3: Unified diff parser

**Files:**
- Create: `src/etckeeper_manager/web/__init__.py`, `web/diff.py`
- Test: `tests/unit/test_diff.py`

**Interfaces:**
- Produces dataclasses:
  - `DiffLine(kind: Literal["add","del","context"], old_no: int | None, new_no: int | None, text: str)`
  - `DiffHunk(header: str, lines: tuple[DiffLine, ...])`
  - `ParsedDiff(old_path: str | None, new_path: str | None, hunks: tuple[DiffHunk, ...], binary: bool, meta: tuple[str, ...])`
- Produces: `parse_unified_diff(patch: str) -> list[ParsedDiff]`.

- [ ] **Step 1: Write failing tests**

`tests/unit/test_diff.py`:

```python
from etckeeper_manager.web.diff import parse_unified_diff


PATCH = """diff --git a/etc/a b/etc/a
--- a/etc/a
+++ b/etc/a
@@ -1,2 +1,2 @@
 keep
-old
+new
"""


def test_parse_numbers_and_kinds() -> None:
    [diff] = parse_unified_diff(PATCH)
    assert (diff.old_path, diff.new_path) == ("a/etc/a", "b/etc/a")
    assert len(diff.hunks) == 1
    lines = diff.hunks[0].lines
    assert [(l.kind, l.old_no, l.new_no, l.text) for l in lines] == [
        ("context", 1, 1, "keep"),
        ("del", 2, None, "old"),
        ("add", None, 2, "new"),
    ]


def test_binary_and_no_newline_marker() -> None:
    [binary] = parse_unified_diff("diff --git a/x b/x\nBinary files a/x and b/x differ\n")
    assert binary.binary is True and binary.hunks == ()
    [text] = parse_unified_diff("--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n\\ No newline at end of file\n")
    assert text.hunks[0].lines[-1].text == "b"


def test_empty_patch() -> None:
    assert parse_unified_diff("") == []
```

- [ ] **Step 2: Run test to verify failure**

Run: `uv run pytest tests/unit/test_diff.py -v` — expected `ModuleNotFoundError`.

- [ ] **Step 3: Implement parser**

Handle multiple `diff --git` sections, `---`/`+++` headers, `@@ -old,count +new,count @@`
hunk starts (`count` defaults to 1, start 0 allowed), context/add/del lines,
`\\ No newline...` ignored, binary notices, and metadata lines before hunks.
Update line numbers per hunk; do not raise on unrecognized metadata lines
(store in `meta`); malformed hunk lines before any hunk stay in `meta`.

- [ ] **Step 4: Run tests and checks**

Run: `uv run pytest tests/unit/test_diff.py -v` — expected 3 passed.
Run: `uv run ruff check . && uv run mypy` — expected clean.

- [ ] **Step 5: Commit**

```bash
git add src/etckeeper_manager/web/__init__.py src/etckeeper_manager/web/diff.py tests/unit/test_diff.py
git commit -m "add unified diff parser"
```

---

### Task 4: Metadata parser, etckeeper commits, edit/restore file operations

**Files:**
- Create: `src/etckeeper_manager/helper/metadata.py`, `helper/etckeeper.py`, `helper/files.py`
- Test: `tests/unit/test_helper_metadata.py`, `tests/unit/test_helper_files.py`

**Interfaces:**
- Produces `MetadataOp(kind: Literal["chmod","chown","chgrp","mkdir"], path: str, value: str | None = None)`.
- Produces: `parse_etckeeper_metadata(text: str) -> list[MetadataOp]`, `filter_metadata(ops: Sequence[MetadataOp], paths: AbstractSet[str], *, include_mkdirs: bool = False) -> list[MetadataOp]`, `apply_metadata(ops: Sequence[MetadataOp], root: Path) -> list[str]` (returns relative directories newly created), `remove_empty_dirs(root: Path, rel_paths: Sequence[str]) -> None`.
- Produces `class EtckeeperRunner(root: Path, bin: str = "etckeeper", hostname: str | None = None)` with `commit(message: str) -> str` returning the new `HEAD` SHA; sets `GIT_AUTHOR_NAME/EMAIL` and `GIT_COMMITTER_NAME/EMAIL` to `etckeeper-manager` / `etckeeper-manager@<hostname>` unless already set; invokes `[bin, "commit", message]` in `root`; nonempty message max 2000 chars else raises `HelperError("INVALID_MESSAGE", ...)`, commit failure raises `HelperError("COMMIT_FAILED", ...)`; subprocess inherits `os.environ` with the author/committer overrides added.
- Produces `files.write_bytes_atomic(root: Path, rel_path: str, data: bytes, *, mode: int | None = None, uid: int | None = None, gid: int | None = None) -> None`, `files.delete_worktree_entry(root: Path, rel_path: str) -> None`, `files.restore_entry_from_ref(git: GitRepo, root: Path, path: str, ref: str) -> None`, `files.edit_file(git: GitRepo, etckeeper: EtckeeperRunner, root: Path, path: str, content: str, message: str) -> str`, `files.restore_file(git: GitRepo, etckeeper: EtckeeperRunner, root: Path, path: str, source_ref: str, message: str) -> str`.
- `edit_file` rejects non-tracked, symlink, binary, >1 MiB, or invalid UTF-8 content; `restore_file` fails `PATH_NOT_FOUND` if absent at source ref. Both call `git.ensure_clean()` first and revert the worktree file to its exact pre-operation state if the etckeeper commit fails.

- [ ] **Step 1: Write failing tests**

`tests/unit/test_helper_metadata.py`:

```python
import stat
from pathlib import Path
from etckeeper_manager.helper.metadata import apply_metadata, filter_metadata, parse_etckeeper_metadata


TEXT = """# Generated by etckeeper
maybe chmod 0600 'ssh/sshd_config'
maybe chown 'root' 'ssh/sshd_config'
mkdir -p 'empty dir'
maybe chmod 0700 '.etckeeper'
"""


def test_parse_and_filter() -> None:
    ops = parse_etckeeper_metadata(TEXT)
    assert [(o.kind, o.path, o.value) for o in ops] == [
        ("chmod", "ssh/sshd_config", "0600"),
        ("chown", "ssh/sshd_config", "root"),
        ("mkdir", "empty dir", None),
        ("chmod", ".etckeeper", "0700"),
    ]
    filtered = filter_metadata(ops, {"ssh/sshd_config"})
    assert [o.path for o in filtered] == ["ssh/sshd_config", "ssh/sshd_config"]
    assert len(filter_metadata(ops, {"ssh/sshd_config"}, include_mkdirs=True)) == 3


def test_apply_metadata(tmp_path: Path) -> None:
    (tmp_path / "ssh").mkdir()
    (tmp_path / "ssh" / "sshd_config").write_text("x")
    created = apply_metadata(parse_etckeeper_metadata(TEXT), tmp_path)
    assert created == ["empty dir"]
    assert stat.S_IMODE((tmp_path / "ssh" / "sshd_config").stat().st_mode) == 0o600
    assert (tmp_path / "empty dir").is_dir()
```

`tests/unit/test_helper_files.py`:

```python
from pathlib import Path
import pytest
from etckeeper_manager.helper.etckeeper import EtckeeperRunner
from etckeeper_manager.helper.files import edit_file, restore_file
from etckeeper_manager.helper.git import GitRepo
from tests.support import git, init_repo, make_stub_etckeeper


def _setup(tmp_path: Path):
    repo = init_repo(tmp_path / "etc")
    (repo / "a.conf").write_text("one\n")
    (repo / ".etckeeper").write_text("maybe chmod 0640 'a.conf'\n")
    git(repo, "add", "--all"); git(repo, "commit", "-m", "base")
    stub = make_stub_etckeeper(tmp_path / "etckeeper")
    return repo, GitRepo(repo), EtckeeperRunner(repo, bin=str(stub))


def test_edit_and_restore_create_commits(tmp_path: Path) -> None:
    repo, g, e = _setup(tmp_path)
    sha = edit_file(g, e, repo, "a.conf", "two\n", "edit a")
    assert g.head_sha() == sha and (repo / "a.conf").read_text() == "two\n"
    assert git(repo, "log", "-1", "--format=%an").strip() == "etckeeper-manager"
    old = g.resolve_commit("HEAD~1")
    sha2 = restore_file(g, e, repo, "a.conf", old, "restore a")
    assert (repo / "a.conf").read_text() == "one\n"
    assert g.head_sha() == sha2
    assert g.dirty_paths() == []


def test_edit_commit_failure_restores_original(tmp_path: Path, monkeypatch) -> None:
    repo, g, e = _setup(tmp_path)
    monkeypatch.setenv("STUB_ETCKEEPER_FAIL", "1")
    with pytest.raises(Exception):
        edit_file(g, e, repo, "a.conf", "bad\n", "edit")
    assert (repo / "a.conf").read_text() == "one\n"
    assert g.dirty_paths() == []


def test_restore_deleted_file_and_failure_rollback(tmp_path: Path, monkeypatch) -> None:
    repo, g, e = _setup(tmp_path)
    old = g.head_sha()
    (repo / "a.conf").unlink(); git(repo, "add", "-A"); git(repo, "commit", "-m", "delete")
    monkeypatch.setenv("STUB_ETCKEEPER_FAIL", "1")
    with pytest.raises(Exception):
        restore_file(g, e, repo, "a.conf", old, "restore")
    assert not (repo / "a.conf").exists() and g.dirty_paths() == []
    monkeypatch.delenv("STUB_ETCKEEPER_FAIL")
    sha = restore_file(g, e, repo, "a.conf", old, "restore deleted")
    assert (repo / "a.conf").read_text() == "one\n"
    assert g.head_sha() == sha and g.dirty_paths() == []


def test_edit_refuses_dirty_or_non_text(tmp_path: Path) -> None:
    repo, g, e = _setup(tmp_path)
    (repo / "a.conf").write_text("dirty\n")
    with pytest.raises(Exception):
        edit_file(g, e, repo, "a.conf", "x", "edit")
    (repo / "a.conf").write_text("one\n")
    (repo / "link").symlink_to("a.conf")
    git(repo, "add", "link"); git(repo, "commit", "-m", "link")
    with pytest.raises(Exception):
        edit_file(g, e, repo, "link", "x", "edit")
```

- [ ] **Step 2: Run tests to verify failure**

Run: `uv run pytest tests/unit/test_helper_metadata.py tests/unit/test_helper_files.py -v` — expected module errors.

- [ ] **Step 3: Implement metadata, runner, and file operations**

`parse_etckeeper_metadata` uses `shlex.split` per line; accepts only blank/comment,
`maybe chmod <octal> <path>`, `maybe chown <name> <path>`,
`maybe chgrp <name> <path>`, `mkdir -p <path>`; validates each path; unknown
command raises `HelperError("METADATA_INVALID", ...)`. `apply_metadata` never
shells out; uses `os.chmod`, `shutil.chown`/`os.chown`, `Path.mkdir`, validates
paths and ensures destination stays under `root`; skips absent targets for
`maybe` ops. `write_bytes_atomic` creates a temp file in the target parent,
sets mode/owner, `os.replace`s, and rejects target symlinks/non-contained
paths. `restore_entry_from_ref` checks out blob bytes/mode/symlink from Git
without changing `HEAD`; deletes existing target if absent. On etckeeper
commit failure, both `edit_file` and `restore_file` restore the captured
snapshot (bytes/type/mode/owner or absence), clear any staged change for that
path left by etckeeper (`git reset -q -- <path>` / equivalent), and re-raise
`HelperError`.

- [ ] **Step 4: Run tests and checks**

Run: `uv run pytest tests/unit/test_helper_metadata.py tests/unit/test_helper_files.py -v` — expected passed.
Run: `uv run ruff check . && uv run mypy` — expected clean.

- [ ] **Step 5: Commit**

```bash
git add src/etckeeper_manager/helper/metadata.py src/etckeeper_manager/helper/etckeeper.py src/etckeeper_manager/helper/files.py tests/unit/test_helper_metadata.py tests/unit/test_helper_files.py
git commit -m "add metadata parser and edit/restore file operations"
```

---

### Task 5: Etckeeper configuration parser and validator

**Files:**
- Create: `src/etckeeper_manager/helper/config.py`
- Test: `tests/unit/test_helper_config.py`

**Interfaces:**
- Produces constants: `EDITABLE_KEYS = ("HIGHLEVEL_PACKAGE_MANAGER", "LOWLEVEL_PACKAGE_MANAGER", "AVOID_DAILY_AUTOCOMMITS", "AVOID_SPECIAL_FILE_WARNING", "AVOID_COMMIT_BEFORE_INSTALL", "PUSH_REMOTE", "GIT_COMMIT_OPTIONS")`, `BOOLEAN_KEYS = ("AVOID_DAILY_AUTOCOMMITS", "AVOID_SPECIAL_FILE_WARNING", "AVOID_COMMIT_BEFORE_INSTALL")`, `CHOICES = {"HIGHLEVEL_PACKAGE_MANAGER": ("apt","dnf","yum","zypper","pacman","apk"), "LOWLEVEL_PACKAGE_MANAGER": ("dpkg","rpm","pacman","apk")}`.
- Produces: `parse_etckeeper_config(text: str) -> dict[str, str | bool]` returning effective values for `VCS` (always `"git"`), all `EDITABLE_KEYS`; booleans are `True` only when uncommented value is `1`; strings are quote-stripped.
- Produces: `update_etckeeper_config(text: str, updates: Mapping[str, object]) -> str` — validates keys/values, preserves comments and unrelated lines, sets booleans to `KEY=1` or comments active lines out, writes strings as `KEY="value"`, appends missing keys; raises `HelperError("CONFIG_INVALID", ...)` on bad key/value and `HelperError("CONFIG_READ_ONLY", ...)` if `VCS` is not `"git"`.

- [ ] **Step 1: Write failing tests**

`tests/unit/test_helper_config.py`:

```python
import pytest
from etckeeper_manager.helper.config import parse_etckeeper_config, update_etckeeper_config


SAMPLE = """# keep this comment
VCS="git"
#AVOID_DAILY_AUTOCOMMITS=1
HIGHLEVEL_PACKAGE_MANAGER=apt
LOWLEVEL_PACKAGE_MANAGER=dpkg
PUSH_REMOTE=""
GIT_COMMIT_OPTIONS=""
"""


def test_parse_effective_values() -> None:
    values = parse_etckeeper_config(SAMPLE)
    assert values["VCS"] == "git"
    assert values["AVOID_DAILY_AUTOCOMMITS"] is False
    assert values["HIGHLEVEL_PACKAGE_MANAGER"] == "apt"


def test_update_preserves_comments_and_sets_toggle() -> None:
    out = update_etckeeper_config(SAMPLE, {"AVOID_DAILY_AUTOCOMMITS": True, "PUSH_REMOTE": "origin backup"})
    assert "# keep this comment" in out
    assert "\nAVOID_DAILY_AUTOCOMMITS=1\n" in out
    assert 'PUSH_REMOTE="origin backup"' in out


@pytest.mark.parametrize("bad", ["x; rm -rf /", "$(id)", "`id`", 'a"b', "a\nb"])
def test_injection_rejected(bad: str) -> None:
    with pytest.raises(Exception):
        update_etckeeper_config(SAMPLE, {"GIT_COMMIT_OPTIONS": bad})


def test_bad_key_and_vcs_change_rejected() -> None:
    with pytest.raises(Exception):
        update_etckeeper_config(SAMPLE, {"VCS": "hg"})
    with pytest.raises(Exception):
        update_etckeeper_config(SAMPLE, {"UNKNOWN": "x"})
```

- [ ] **Step 2: Run test to verify failure**

Run: `uv run pytest tests/unit/test_helper_config.py -v` — expected module error.

- [ ] **Step 3: Implement parser/validator**

Value rules: package managers must be in `CHOICES`; booleans require `bool`;
`PUSH_REMOTE` empty or space-separated tokens matching
`^[A-Za-z0-9][A-Za-z0-9._-]*$`; `GIT_COMMIT_OPTIONS` matches
`^[A-Za-z0-9 _.,=:/@+-]*$`; no newline/control chars; `VCS` can only remain
`"git"` (reject in updates otherwise). Handle both `#KEY=1` and active
`KEY=1`; preserve quoted/unquoted input lines untouched except updated keys.

- [ ] **Step 4: Run tests and checks**

Run: `uv run pytest tests/unit/test_helper_config.py -v` — expected passed.
Run: `uv run ruff check . && uv run mypy` — expected clean.

- [ ] **Step 5: Commit**

```bash
git add src/etckeeper_manager/helper/config.py tests/unit/test_helper_config.py
git commit -m "add etckeeper config parser and validation"
```

---

### Task 6: Temporary rollback state machine

**Files:**
- Create: `src/etckeeper_manager/helper/rollback.py`
- Test: `tests/unit/test_helper_rollback.py`

**Interfaces:**
- Produces `RollbackState` dataclass fields: `id: str`, `base_commit: str`, `target_commit: str`, `scope: Literal["files","all"]`, `paths: tuple[str, ...]`, `timeout_seconds: int`, `started_at: int`, `expires_at: int`, `created_dirs: tuple[str, ...] = ()`; `to_dict() -> dict[str, object]` and `from_dict(data: Mapping[str, object]) -> RollbackState`.
- Produces `class RollbackManager(git: GitRepo, etckeeper: EtckeeperRunner, etc_dir: Path, state_dir: Path, now: Callable[[], float] = time.time)`:
  - `read_state() -> RollbackState | None`
  - `status() -> dict[str, object] | None` (`id, target_commit, target_short, scope, paths, timeout_seconds, started_at, expires_at, remaining_seconds, server_now`)
  - `start(target_ref: str, scope: str, paths: Sequence[str] | None, timeout_seconds: int) -> RollbackState`
  - `end(*, force: bool = False) -> str | None` (backup directory path if created; `HelperError("NO_ROLLBACK")` if none; `HelperError("ROLLBACK_DEVIATIONS", ..., {"paths": [...]})` when deviations exist and not forced)
  - `reap() -> str | None`
  - `guard() -> str | None` (reap expired, then return a blocking message if still active, else `None`)
- State file: `<state_dir>/rollback.json`, written atomically with mode `0600`; lock file `<state_dir>/helper.lock` acquired via `fcntl.flock` for mutations. Timeout accepted only `60 <= timeout_seconds <= 86400`; scopes only `"files"`/`"all"`; start requires clean tree and no existing state.

- [ ] **Step 1: Write failing tests**

`tests/unit/test_helper_rollback.py`:

```python
import json
from pathlib import Path
import pytest
from etckeeper_manager.helper.etckeeper import EtckeeperRunner
from etckeeper_manager.helper.git import GitRepo
from etckeeper_manager.helper.rollback import RollbackManager
from tests.support import git, init_repo, make_stub_etckeeper


class Clock:
    def __init__(self) -> None: self.t = 1_800_000_000.0
    def __call__(self) -> float: return self.t


def _setup(tmp_path: Path):
    repo = init_repo(tmp_path / "etc")
    (repo / "a").write_text("base-a\n")
    (repo / "b").write_text("base-b\n")
    (repo / ".etckeeper").write_text("maybe chmod 0600 'a'\n")
    git(repo, "add", "--all"); git(repo, "commit", "-m", "base")
    old = GitRepo(repo).head_sha()
    (repo / "a").write_text("target-a\n")
    (repo / "c").write_text("target-c\n")
    (repo / "b").unlink()
    (repo / ".etckeeper").write_text("maybe chmod 0640 'a'\nmaybe chmod 0644 'c'\nmkdir -p 'newdir'\n")
    git(repo, "add", "--all"); git(repo, "commit", "-m", "target")
    stub = make_stub_etckeeper(tmp_path / "etckeeper")
    g = GitRepo(repo); e = EtckeeperRunner(repo, bin=str(stub)); clock = Clock()
    rm = RollbackManager(g, e, repo, tmp_path / "state", now=clock)
    return repo, g, rm, clock, old, g.head_sha()


def test_broad_rollback_and_manual_end(tmp_path: Path) -> None:
    repo, g, rm, clock, base, target = _setup(tmp_path)
    state = rm.start(target, "all", None, 900)
    assert state.base_commit == base and state.target_commit == target
    assert (repo / "a").read_text() == "target-a\n" and not (repo / "b").exists()
    assert (repo / "c").read_text() == "target-c\n"
    assert (repo / "newdir").is_dir()
    assert g.head_sha() == base
    assert rm.guard() is not None
    assert rm.end() is None
    assert (repo / "a").read_text() == "base-a\n" and (repo / "b").read_text() == "base-b\n"
    assert not (repo / "c").exists() and not (repo / "newdir").exists()
    assert g.dirty_paths() == []
    assert g.head_sha() == base and rm.read_state() is None


def test_targeted_and_timeout_survives_new_manager(tmp_path: Path) -> None:
    repo, g, rm, clock, base, target = _setup(tmp_path)
    rm.start(target, "files", ["a"], 60)
    assert (repo / "a").read_text() == "target-a\n"
    assert (repo / "b").read_text() == "base-b\n"
    clock.t += 61
    rm2 = RollbackManager(g, EtckeeperRunner(repo, bin=str(tmp_path / "etckeeper")), repo, tmp_path / "state", now=clock)
    assert rm2.guard() is None
    assert rm2.read_state() is None
    assert (repo / "a").read_text() == "base-a\n"


def test_deviations_require_force_and_are_backed_up(tmp_path: Path) -> None:
    repo, g, rm, clock, base, target = _setup(tmp_path)
    rm.start(target, "all", None, 900)
    (repo / "a").write_text("external edit\n")
    (repo / "untracked").write_text("keep me\n")
    with pytest.raises(Exception) as exc:
        rm.end()
    assert exc.value.code == "ROLLBACK_DEVIATIONS"
    assert set(exc.value.details["paths"]) >= {"a", "untracked"}
    backup = rm.end(force=True)
    assert backup and Path(backup).is_dir()
    saved = json.loads((Path(backup) / "recovery.json").read_text())
    assert "a" in saved["paths"]
    assert (repo / "a").read_text() == "base-a\n"
    assert not (repo / "untracked").exists()
```

- [ ] **Step 2: Run test to verify failure**

Run: `uv run pytest tests/unit/test_helper_rollback.py -v` — expected module error.

- [ ] **Step 3: Implement rollback manager**

Compute changed paths via `git.changed_paths(base, target)` (treat statuses as
delete/add; no rename following). Persist state before applying overlay; on
apply failure restore base and clear state. Overlay target entries/deletions
and apply target `.etckeeper` metadata (filtered for targeted; all ops including
`mkdir` for broad), recording created directories. On end/force restore base
entries/deletions and base metadata, remove created empty directories, verify
`git.dirty_paths() == []`, then clear state. Deviations include state paths
whose actual worktree content/type differs from target plus dirty paths not in
`state.paths`. On force/auto backup, create
`<state_dir>/recovery/<id>-<timestamp>/` with `changes.patch`
(`git diff --binary target` for working tree), copies of deviating existing
paths, and `recovery.json` (`{"paths": [...], "created_at": ...}`), then remove
extra deviating paths so the base tree is exact. `reap` calls `end(force=True)`
only when `now >= expires_at`. `guard` calls `reap` then returns
`"Temporary rollback is active; finish or wait for timeout before committing or running apt."`
if state remains.

- [ ] **Step 4: Run tests and checks**

Run: `uv run pytest tests/unit/test_helper_rollback.py -v` — expected passed.
Run: `uv run ruff check . && uv run mypy` — expected clean.

- [ ] **Step 5: Commit**

```bash
git add src/etckeeper_manager/helper/rollback.py tests/unit/test_helper_rollback.py
git commit -m "add temporary rollback state machine"
```

---

### Task 7: Apt tagging logic

**Files:**
- Create: `src/etckeeper_manager/helper/tagging.py`
- Test: `tests/unit/test_helper_tagging.py`

**Interfaces:**
- Produces: `apt_tag_enabled(state_dir: Path) -> bool`, `set_apt_tag_enabled(state_dir: Path, enabled: bool) -> None` using flag file `<state_dir>/apt-tag.enabled`; missing file means enabled by default, `set_apt_tag_enabled` writes `"1\n"` or `"0\n"` atomically (`0700` directory).
- Produces `class AptTagger(git: GitRepo, state_dir: Path, run_dir: Path, now: Callable[[], datetime] | None = None)`:
  - `head_file() -> Path` = `<run_dir>/apt-head`
  - `record_head() -> str | None` — if disabled returns `None`; else writes current `HEAD` SHA to head file and returns it.
  - `tag_after_run() -> str | None` — always removes head file; if disabled, no head file, or `HEAD` equals recorded SHA returns `None`; otherwise creates annotated tag `apt-YYYYMMDD-HHMMSS` (local time via `now` or `datetime.now()`; suffix `-2`, `-3` on collision) on current `HEAD` with the commit message as annotation, returns tag name.

- [ ] **Step 1: Write failing tests**

`tests/unit/test_helper_tagging.py`:

```python
from datetime import datetime
from pathlib import Path
from etckeeper_manager.helper.git import GitRepo
from etckeeper_manager.helper.tagging import AptTagger, apt_tag_enabled, set_apt_tag_enabled
from tests.support import git, init_repo


def test_toggle_and_tag_only_on_new_commit(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "etc")
    (repo / "a").write_text("1\n"); git(repo, "add", "-A"); git(repo, "commit", "-m", "one")
    g = GitRepo(repo); state = tmp_path / "state"; run = tmp_path / "run"
    assert apt_tag_enabled(state) is True
    set_apt_tag_enabled(state, False); assert apt_tag_enabled(state) is False
    set_apt_tag_enabled(state, True); assert apt_tag_enabled(state) is True
    now = lambda: datetime(2026, 12, 16, 2, 15, 0)
    tagger = AptTagger(g, state, run, now=now)
    assert tagger.record_head() == g.head_sha()
    assert tagger.tag_after_run() is None
    (repo / "a").write_text("2\n"); git(repo, "add", "-A"); git(repo, "commit", "-m", "two")
    tagger.record_head()
    assert tagger.tag_after_run() == "apt-20261216-021500"
    assert g.head_commit().tags == ("apt-20261216-021500",)
    assert not tagger.head_file().exists()
    tagger.record_head(); git(repo, "commit", "--allow-empty", "-m", "empty")
    assert tagger.tag_after_run() == "apt-20261216-021500-2"
```

- [ ] **Step 2: Run test to verify failure**

Run: `uv run pytest tests/unit/test_helper_tagging.py -v` — expected module error.

- [ ] **Step 3: Implement tagging**

Ensure `run_dir` exists with mode `0700` when writing head file. Collision check
uses `git.tag_exists(candidate)`; loop suffix from `-2`. `tag_after_run` uses
`try/finally` to unlink head file. Annotation is `git.commit_message(head)`.

- [ ] **Step 4: Run tests and checks**

Run: `uv run pytest tests/unit/test_helper_tagging.py -v` — expected passed.
Run: `uv run ruff check . && uv run mypy` — expected clean.

- [ ] **Step 5: Commit**

```bash
git add src/etckeeper_manager/helper/tagging.py tests/unit/test_helper_tagging.py
git commit -m "add apt tagging logic"
```

---

### Task 8: Helper service dispatch and CLI entrypoint

**Files:**
- Create: `src/etckeeper_manager/helper/service.py`, `helper/cli.py`
- Test: `tests/unit/test_helper_service.py`, `tests/unit/test_helper_cli.py`

**Interfaces:**
- Produces `HelperPaths` dataclass: `etc_dir: Path = Path("/etc")`, `state_dir: Path = Path("/var/lib/etckeeper-manager")`, `run_dir: Path = Path("/run/etckeeper-manager")`, `git_bin: str = "git"`, `etckeeper_bin: str = "etckeeper"`; property `etckeeper_conf -> Path` = `etc_dir / "etckeeper" / "etckeeper.conf"`.
- Produces `class HelperService(paths: HelperPaths, now: Callable[[], float] = time.time)` with `handle(op: str, params: Mapping[str, object]) -> dict[str, object]`, plus `reap() -> str | None`, `guard_commit() -> str | None`, `guard_apt() -> str | None`, `apt_pre() -> None`, `apt_post() -> str | None`.
- Public ops accepted by `handle` and returned data keys:
  - `status` → `head` (`dict | None` with `sha, short, subject, author_name, author_email, committed_at, tags`), `branch`, `dirty_paths`, `rollback` (status dict or `None`), `apt_tag_enabled`. Calls `reap()` first.
  - `tree` params `ref` default `"HEAD"` → `ref` (resolved sha), `paths` (`[{path, mode, kind}]`).
  - `commits` params `limit` default 100, `offset` default 0, `path` optional → `commits` (`[commit dicts]`), `has_more`.
  - `file_content` params `path`, `ref` default `"HEAD"` → fields `path, ref, kind, content, size, mode, editable, truncated`.
  - `edit_file` params `path, content, message` → `sha`, `subject`.
  - `restore_file` params `path, source_ref, message` → `sha`, `subject`.
  - `compare` params `path`, `commits` (list of ≥2 refs) → `path`, `sections`: combined oldest→newest then consecutive steps; each `{kind: "combined"|"step", from_ref, to_ref, patch, truncated}`.
  - `get_config` → `fields` (values from parser), `choices` (`CHOICES` as lists), `readonly` (`{"VCS": "git"}`).
  - `update_config` params `values` → `changed: bool`, `sha: str | None`; requires clean tree, writes/validates via config helpers, commits via etckeeper, restores original config on commit failure.
  - `set_apt_tag` params `enabled` → `enabled`.
  - `rollback_start` params `target_ref, scope, paths, timeout_seconds` → `rollback` status dict.
  - `rollback_end` params `force` default `False` → `backup_path: str | None`.
- Internal methods: `guard_commit`/`guard_apt` call `RollbackManager.guard()`; `apt_pre` if no active rollback calls `AptTagger.record_head()`; `apt_post` if no active rollback calls `AptTagger.tag_after_run()`.
- `helper.cli.main(argv: Sequence[str] | None = None, *, paths: HelperPaths | None = None, stdin: TextIO | None = None, stdout: TextIO | None = None, stderr: TextIO | None = None) -> int`:
  - no args: read JSON `{"op": str, "params": dict}` from stdin, dispatch through `HelperService.handle`, print
    `{"ok": true, "data": ...}` or `{"ok": false, "error": {"code", "message", "details"}}`; unknown op → `UNKNOWN_OP`; invalid JSON → `INVALID_REQUEST`; HTTP-like protocol returns exit 0.
  - internal args: `--reap`, `--guard-commit`, `--guard-apt`, `--record-apt-head`, `--tag-apt`. Guards print blocking message to stderr and return 1 when active/restore fails, else 0. `--record-apt-head`/`--tag-apt` log errors and return 0. `--reap` returns 1 on restore failure else 0.

- [ ] **Step 1: Write failing tests**

`tests/unit/test_helper_service.py`:

```python
from pathlib import Path
import pytest
from etckeeper_manager.helper.errors import HelperError
from etckeeper_manager.helper.service import HelperPaths, HelperService
from tests.support import git, init_repo, make_stub_etckeeper


def _service(tmp_path: Path):
    repo = init_repo(tmp_path / "etc")
    (repo / "etckeeper").mkdir()
    conf = repo / "etckeeper" / "etckeeper.conf"
    conf.write_text('VCS="git"\nHIGHLEVEL_PACKAGE_MANAGER=apt\nLOWLEVEL_PACKAGE_MANAGER=dpkg\n')
    (repo / "a.conf").write_text("one\n")
    git(repo, "add", "--all"); git(repo, "commit", "-m", "base")
    stub = make_stub_etckeeper(tmp_path / "etckeeper-bin")
    return repo, conf, HelperService(HelperPaths(etc_dir=repo, state_dir=tmp_path / "state", run_dir=tmp_path / "run", etckeeper_bin=str(stub)))


def test_edit_restore_compare_and_config(tmp_path: Path) -> None:
    repo, conf, svc = _service(tmp_path)
    head = svc.handle("status", {})["head"]
    old = head["sha"]
    edited = svc.handle("edit_file", {"path": "a.conf", "content": "two\n", "message": "edit"})
    assert edited["sha"] != old
    diff = svc.handle("compare", {"path": "a.conf", "commits": [old, edited["sha"]]})
    assert len(diff["sections"]) == 2 and diff["sections"][0]["kind"] == "combined"
    assert "+two" in diff["sections"][0]["patch"]
    restored = svc.handle("restore_file", {"path": "a.conf", "source_ref": old, "message": "restore"})
    assert (repo / "a.conf").read_text() == "one\n" and restored["sha"]
    updated = svc.handle("update_config", {"values": {"AVOID_DAILY_AUTOCOMMITS": True}})
    assert updated["changed"] is True and "AVOID_DAILY_AUTOCOMMITS=1" in conf.read_text()


def test_dirty_tree_and_rollback_blocks_mutations(tmp_path: Path) -> None:
    repo, _conf, svc = _service(tmp_path)
    old = svc.handle("status", {})["head"]["sha"]
    (repo / "a.conf").write_text("two\n"); git(repo, "add", "-A"); git(repo, "commit", "-m", "two")
    target = svc.handle("status", {})["head"]["sha"]
    svc.handle("rollback_start", {"target_ref": old, "scope": "all", "paths": None, "timeout_seconds": 60})
    with pytest.raises(HelperError) as exc:
        svc.handle("edit_file", {"path": "a.conf", "content": "x", "message": "x"})
    assert exc.value.code == "ROLLBACK_ACTIVE"
    with pytest.raises(HelperError):
        svc.handle("rollback_start", {"target_ref": target, "scope": "all", "paths": None, "timeout_seconds": 60})


def test_update_config_requires_clean_tree_and_restores_on_failure(tmp_path: Path, monkeypatch) -> None:
    repo, conf, svc = _service(tmp_path)
    before = conf.read_text()
    (repo / "a.conf").write_text("dirty\n")
    with pytest.raises(HelperError) as exc:
        svc.handle("update_config", {"values": {"AVOID_DAILY_AUTOCOMMITS": True}})
    assert exc.value.code == "TREE_DIRTY"
    assert conf.read_text() == before
    (repo / "a.conf").write_text("one\n")
    monkeypatch.setenv("STUB_ETCKEEPER_FAIL", "1")
    with pytest.raises(HelperError):
        svc.handle("update_config", {"values": {"AVOID_DAILY_AUTOCOMMITS": True}})
    assert conf.read_text() == before
```

`tests/unit/test_helper_cli.py`:

```python
import json
from io import StringIO
from pathlib import Path
from etckeeper_manager.helper.cli import main
from etckeeper_manager.helper.service import HelperPaths
from tests.support import git, init_repo, make_stub_etckeeper


def _paths(tmp_path: Path) -> HelperPaths:
    repo = init_repo(tmp_path / "etc")
    (repo / "a").write_text("1\n"); git(repo, "add", "-A"); git(repo, "commit", "-m", "one")
    stub = make_stub_etckeeper(tmp_path / "etckeeper")
    return HelperPaths(etc_dir=repo, state_dir=tmp_path / "state", run_dir=tmp_path / "run", etckeeper_bin=str(stub))


def test_cli_json_and_guard(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    out, err = StringIO(), StringIO()
    rc = main([], paths=paths, stdin=StringIO(json.dumps({"op": "status", "params": {}})), stdout=out, stderr=err)
    assert rc == 0 and json.loads(out.getvalue())["ok"] is True
    out = StringIO()
    main([], paths=paths, stdin=StringIO(json.dumps({"op": "nope", "params": {}})), stdout=out, stderr=err)
    assert json.loads(out.getvalue())["error"]["code"] == "UNKNOWN_OP"
    assert main(["--guard-commit"], paths=paths, stdin=StringIO(), stdout=StringIO(), stderr=StringIO()) == 0


def test_cli_apt_hooks_tag_new_commit(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    assert main(["--record-apt-head"], paths=paths, stdin=StringIO(), stdout=StringIO(), stderr=StringIO()) == 0
    repo = paths.etc_dir
    (repo / "a").write_text("2\n"); git(repo, "add", "-A"); git(repo, "commit", "-m", "two")
    assert main(["--tag-apt"], paths=paths, stdin=StringIO(), stdout=StringIO(), stderr=StringIO()) == 0
    tags = git(repo, "tag", "--list", "apt-*").strip().splitlines()
    assert len(tags) == 1 and tags[0].startswith("apt-")
```

- [ ] **Step 2: Run tests to verify failure**

Run: `uv run pytest tests/unit/test_helper_service.py tests/unit/test_helper_cli.py -v` — expected module errors.

- [ ] **Step 3: Implement service and CLI**

`HelperService.handle` dispatches through a fixed op map; rejects unknown ops
with `UNKNOWN_OP`, validates required params, converts dataclasses to plain
dict/list structures, and wraps `rollback_end` deviations. Ensure any public
mutation rejects with `HelperError("ROLLBACK_ACTIVE", ...)` when
`rollback.read_state()` exists (except `rollback_end` and `set_apt_tag`/reads;
status reaps first). `compare` validates refs/path, resolves commits, sorts by
`commit_timestamp` ascending (stable), computes combined + each consecutive
pair with `git.diff`. `cli.main` implements exact protocol/internal behavior,
uses default `HelperPaths()` when `paths` is None, and never outputs anything
other than protocol JSON on stdout for no-arg mode.

- [ ] **Step 4: Run tests and checks**

Run: `uv run pytest tests/unit/test_helper_service.py tests/unit/test_helper_cli.py -v` — expected passed.
Run: `uv run ruff check . && uv run mypy` — expected clean.

- [ ] **Step 5: Commit**

```bash
git add src/etckeeper_manager/helper/service.py src/etckeeper_manager/helper/cli.py tests/unit/test_helper_service.py tests/unit/test_helper_cli.py
git commit -m "add helper service dispatch and CLI"
```

---

### Task 9: App factory, session auth, CSRF, login/logout

**Files:**
- Create: `src/etckeeper_manager/main.py`, `web/deps.py`, `web/templates/base.html`, `web/templates/login.html`, `web/templates/workspace.html` (placeholder), `web/static/style.css`, `web/static/app.js`, `web/routes/__init__.py`, `web/routes/auth.py`, `web/routes/workspace.py` (placeholder `GET /`)
- Modify: `src/etckeeper_manager/__init__.py`
- Modify: `tests/support.py` (add `hidden_csrf(html: str) -> str`), create `tests/fakes.py`, `tests/conftest.py`
- Test: `tests/integration/test_auth.py`

**Interfaces:**
- Produces `create_app(settings: Settings | None = None, helper: HelperClient | None = None) -> FastAPI`; stores `app.state.settings`, `app.state.helper`, `app.state.templates = Jinja2Templates(directory=...)`; adds `SessionMiddleware(secret_key=settings.session_secret, max_age=settings.session_max_age_seconds, same_site="lax", https_only=settings.cookie_secure)`; mounts `/static`; installs `AuthenticationRequired` handler; includes routers.
- Produces `main() -> None` loading settings and running uvicorn with `settings.host/port`.
- Produces `web.deps`: `AuthenticationRequired`, `get_settings(request) -> Settings`, `get_helper(request) -> HelperClient`, `get_templates(request) -> Jinja2Templates`, `require_admin(request: Request) -> None`, `ensure_csrf_token(request: Request) -> str`, `verify_csrf(request: Request, supplied: str | None) -> None`, `async def require_csrf(request: Request) -> None`.
- Auth routes: `GET /login` (200 HTML, sets CSRF token if absent; authenticated redirects `/`), `POST /login` (form `username`, `password`, `csrf_token`; invalid CSRF 403; bad credentials render login with status 401 and generic error after `asyncio.sleep(0.2)`; success resets session, stores `authenticated=True`, new csrf, 303 `/`), `POST /logout` (admin+CSRF; clears session; 303 `/login`).
- `AuthenticationRequired` handler: unauthenticated GET non-HTMX page → 303 `/login`; HTMX GET (`HX-Request: true`) or non-GET → JSON 401 `{"detail": "Authentication required"}`.
- Test support `tests/fakes.py`: `class FakeHelper` with `calls: list[tuple[str, dict[str, object]]]`, `responses: dict[str, object]`, `call(op, params=None)` recording calls and returning configured data, raising configured exceptions, or calling a configured callable. `tests/support.py` adds `hidden_csrf(html: str) -> str` extracting the value from `name="csrf_token"` hidden input. `tests/conftest.py`: fixtures `settings`, `fake_helper`, `app`, `client` (AsyncClient/ASGITransport), and `login` returning an async helper that GETs `/login`, extracts `hidden_csrf`, and POSTs username/password/CSRF expecting 303. Use password `test-password`.

- [ ] **Step 1: Write failing tests**

`tests/integration/test_auth.py`:

```python
from httpx import AsyncClient
from tests.support import hidden_csrf


async def test_unauth_redirect_and_htmx_401(client: AsyncClient) -> None:
    r = await client.get("/")
    assert r.status_code == 303 and r.headers["location"] == "/login"
    r = await client.get("/", headers={"HX-Request": "true"})
    assert r.status_code == 401
    r = await client.post("/logout")
    assert r.status_code == 401


async def test_login_logout_and_csrf(client: AsyncClient, login) -> None:
    page = await client.get("/login")
    assert page.status_code == 200 and "csrf_token" in page.text
    bad = await client.post("/login", data={"username": "admin", "password": "wrong", "csrf_token": "x"})
    assert bad.status_code == 403
    await login(client)
    assert (await client.get("/")).status_code == 200
    home = await client.get("/")
    csrf = hidden_csrf(home.text)
    assert (await client.post("/logout", data={"csrf_token": "wrong"})).status_code == 403
    r = await client.post("/logout", data={"csrf_token": csrf})
    assert r.status_code == 303 and r.headers["location"] == "/login"
    assert (await client.get("/")).status_code == 303
```

- [ ] **Step 2: Run test to verify failure**

Run: `uv run pytest tests/integration/test_auth.py -v` — expected import/app errors.

- [ ] **Step 3: Implement app, dependencies, templates, static**

Vendored HTMX step:

```bash
mkdir -p src/etckeeper_manager/web/static
curl -fsSL https://unpkg.com/htmx.org@2.0.4/dist/htmx.min.js -o src/etckeeper_manager/web/static/htmx.min.js
test -s src/etckeeper_manager/web/static/htmx.min.js
```

`base.html` includes `/static/htmx.min.js`, `/static/style.css`,
`/static/app.js`, nav link for workspace/settings/logout with a CSRF hidden
input in the logout form, a global hidden `csrf_token` input (so every page
allows token extraction/swaps), and a block for content. `login.html` forms `method="post" action="/login"` with
`name="username"`, `name="password"`, hidden `name="csrf_token"`, and renders
`error` if present. Placeholder `workspace.html` contains text
`Etckeeper Manager` and a `csrf_token` meta/hidden token so tests can extract
it. `style.css` provides minimal readable base styles (max-width, system font,
nav, buttons, forms). Set `templates.env.globals` or pass `csrf_token` in every
render context via a helper so templates always have it.

- [ ] **Step 4: Run tests and checks**

Run: `uv run pytest tests/integration/test_auth.py -v` — expected passed.
Run: `uv run ruff check . && uv run mypy` — expected clean.

- [ ] **Step 5: Commit**

```bash
git add src/etckeeper_manager/__init__.py src/etckeeper_manager/main.py src/etckeeper_manager/web tests/fakes.py tests/conftest.py tests/integration/test_auth.py
git commit -m "add app factory, login, session and CSRF"
```

---

### Task 10: Workspace read UI — tree, commits, file view

**Files:**
- Create: `web/tree.py`, `web/routes/workspace.py` (replace placeholder), `web/templates/workspace.html`, `web/templates/partials/_tree.html`, `_commits.html`, `_file.html`
- Modify: `web/routes/__init__.py`
- Test: `tests/unit/test_tree.py`, `tests/integration/test_workspace.py`

**Interfaces:**
- Produces `TreeNode(name: str, path: str, kind: Literal["dir","file","symlink"], children: tuple[TreeNode, ...] = ())` and `build_tree(entries: Sequence[tuple[str, str]]) -> list[TreeNode]` where entries are `(path, kind)`; directories sorted before files, both alphabetically.
- Workspace route `GET /` params `path: str | None = None`, `tree_ref: str = "HEAD"`, `offset: int = 0`, optional `notice: str | None = None`; requires admin; calls helper in order: `status`, `tree` `{"ref": tree_ref}`, `commits` `{"limit": 100, "offset": offset, "path": path}`, and if `path` is set `file_content` `{"path": path, "ref": tree_ref}`. Renders `workspace.html` with `status`, `tree`, `commits`, `file`, `selected_path`, `tree_ref`, `offset`, `notice`.
- Template expectations: tree recursively renders nodes as nested `<details>`/links `/?path=<urlencoded path>&tree_ref=<urlencoded tree_ref>` with checkboxes `name="paths" value="<path>" form="rollback-form"` on file/symlink nodes; commit rows show short SHA, subject, author, date, tag badges (`.tag`), and when a file is selected a restore form posting `/files/restore` with hidden `path` and `source_ref={{ commit.sha }}` plus CSRF; file pane shows path, metadata, content in `<pre>` or symlink target/binary notice; if `file.editable` render edit form posting `/files/edit` with `content` and `message` fields and CSRF; workspace includes a form `id="compare-form"` with `hx-get="/diff"`/`hx-target="#diff-pane"` and commit checkboxes `name="commits" value="{{ commit.sha }}" form="compare-form"` when a file is selected.
- Also supports switching tree to an older commit: links/controls set `tree_ref` to a selected commit SHA; tree request uses that ref.

- [ ] **Step 1: Write failing tests**

`tests/unit/test_tree.py`:

```python
from etckeeper_manager.web.tree import build_tree


def test_build_tree_nested_sorted() -> None:
    roots = build_tree([("z.txt", "file"), ("ssh/sshd_config", "file"), ("apt/sources.list", "file"), ("ssh/link", "symlink")])
    assert [n.name for n in roots] == ["apt", "ssh", "z.txt"]
    ssh = roots[1]
    assert [c.name for c in ssh.children] == ["link", "sshd_config"]
    assert ssh.children[1].path == "ssh/sshd_config" and ssh.children[1].kind == "file"
```

`tests/integration/test_workspace.py`:

```python
from httpx import AsyncClient


STATUS = {"head": {"sha": "a" * 40, "short": "aaaaaaa", "subject": "init", "author_name": "A", "author_email": "a@b", "committed_at": "2026-12-16T00:00:00+00:00", "tags": ["apt-20261216-021500"]}, "branch": "main", "dirty_paths": [], "rollback": None, "apt_tag_enabled": True}
TREE = {"ref": "a" * 40, "paths": [{"path": "ssh/sshd_config", "mode": "100644", "kind": "file"}, {"path": "old.conf", "mode": "100644", "kind": "file"}]}
COMMIT = {"sha": "a" * 40, "short": "aaaaaaa", "author_name": "A", "author_email": "a@b", "authored_at": "2026-12-16T00:00:00+00:00", "committed_at": "2026-12-16T00:00:00+00:00", "subject": "init", "body": "", "tags": ["apt-20261216-021500"]}
FILE = {"path": "ssh/sshd_config", "ref": "a" * 40, "kind": "file", "content": "Port 22\n", "size": 8, "mode": "100644", "editable": True, "truncated": False}


async def test_workspace_renders_tree_commits_and_file(client: AsyncClient, fake_helper, login) -> None:
    fake_helper.responses.update({"status": STATUS, "tree": TREE, "commits": {"commits": [COMMIT], "has_more": False}, "file_content": FILE})
    await login(client)
    r = await client.get("/")
    assert r.status_code == 200 and "ssh/sshd_config" in r.text
    assert "apt-20261216-021500" in r.text and 'name="paths"' in r.text
    r = await client.get("/", params={"path": "ssh/sshd_config"})
    assert r.status_code == 200 and "Port 22" in r.text
    assert ("commits", {"limit": 100, "offset": 0, "path": "ssh/sshd_config"}) in fake_helper.calls
    assert 'action="/files/edit"' in r.text and 'action="/files/restore"' in r.text


async def test_deleted_file_browsable_at_old_commit(client: AsyncClient, fake_helper, login) -> None:
    old = "b" * 40
    fake_helper.responses.update({"status": STATUS, "tree": TREE, "commits": {"commits": [COMMIT], "has_more": False}, "file_content": {**FILE, "path": "old.conf", "ref": old, "content": "old\n"}})
    await login(client)
    r = await client.get("/", params={"path": "old.conf", "tree_ref": old})
    assert r.status_code == 200 and "old.conf" in r.text and "old\n" in r.text
    assert ("tree", {"ref": old}) in fake_helper.calls
```

- [ ] **Step 2: Run tests to verify failure**

Run: `uv run pytest tests/unit/test_tree.py tests/integration/test_workspace.py -v` — expected failures.

- [ ] **Step 3: Implement tree builder, workspace route, templates, styles**

Implement `build_tree` recursively with dict grouping. Route calls helper and on
`HelperError` renders workspace with `error` (status 400/409 as appropriate).
Templates escape content (Jinja autoescape) and use CSS classes `.tree`,
`.commits`, `.tag`, `.file-content`, `.error`, `.notice`; add styles to
`style.css`. Commit template include restore form even if file selected; compare
checkboxes with `name="commits"` and `value="{{ commit.sha }}"`. Tree renders
collapsible `<details open>` with nested children; only files/symlinks carry
checkboxes.

- [ ] **Step 4: Run tests and checks**

Run: `uv run pytest tests/unit/test_tree.py tests/integration/test_workspace.py -v` — expected passed.
Run: `uv run ruff check . && uv run mypy` — expected clean.

- [ ] **Step 5: Commit**

```bash
git add src/etckeeper_manager/web/tree.py src/etckeeper_manager/web/routes/workspace.py src/etckeeper_manager/web/routes/__init__.py src/etckeeper_manager/web/templates src/etckeeper_manager/web/static/style.css tests/unit/test_tree.py tests/integration/test_workspace.py
git commit -m "add workspace tree, commit timeline and file view"
```

---

### Task 11: Edit and restore file UI actions

**Files:**
- Modify: `web/routes/workspace.py`, `web/templates/partials/_file.html`, `_commits.html`
- Test: `tests/integration/test_file_actions.py`

**Interfaces:**
- Route `POST /files/edit` (admin+CSRF; form fields `path`, `content`, `message` optional): default message `Edit {path} via etckeeper-manager`; calls helper `edit_file` with `{"path","content","message"}`; success 303 redirect to `/?path=<quoted>&notice=<urlencoded>`; `HelperError("TREE_DIRTY")` renders workspace with status 409 and dirty paths in `error`; other helper errors status 400.
- Route `POST /files/restore` (admin+CSRF; fields `path`, `source_ref`, `message` optional): default message `Restore {path} from {source_ref[:7]} via etckeeper-manager`; calls helper `restore_file` with `{"path","source_ref","message"}`; same redirect/error behavior.
- Both routes never call helper when admin/CSRF fails; HTMX requests receive HTML partial/full page errors with same status.

- [ ] **Step 1: Write failing tests**

`tests/integration/test_file_actions.py`:

```python
from httpx import AsyncClient
from etckeeper_manager.helper.errors import HelperError
from tests.support import hidden_csrf


async def test_edit_and_restore_success(client: AsyncClient, fake_helper, login) -> None:
    fake_helper.responses.update({
        "status": {"head": None, "branch": "main", "dirty_paths": [], "rollback": None, "apt_tag_enabled": True},
        "tree": {"ref": "HEAD", "paths": []}, "commits": {"commits": [], "has_more": False},
        "file_content": {"path": "a.conf", "ref": "HEAD", "kind": "file", "content": "x", "size": 1, "mode": "100644", "editable": True, "truncated": False},
        "edit_file": {"sha": "c" * 40, "subject": "edit a"},
        "restore_file": {"sha": "d" * 40, "subject": "restore a"},
    })
    await login(client)
    page = await client.get("/", params={"path": "a.conf"})
    csrf = hidden_csrf(page.text)
    r = await client.post("/files/edit", data={"path": "a.conf", "content": "new\n", "message": "", "csrf_token": csrf})
    assert r.status_code == 303 and "path=a.conf" in r.headers["location"]
    assert any(op == "edit_file" and p["message"] == "Edit a.conf via etckeeper-manager" for op, p in fake_helper.calls)
    r = await client.post("/files/restore", data={"path": "a.conf", "source_ref": "b" * 40, "message": "", "csrf_token": csrf})
    assert r.status_code == 303
    restore_call = [p for op, p in fake_helper.calls if op == "restore_file"][-1]
    assert restore_call["message"].startswith("Restore a.conf from bbbbbbb")


async def test_dirty_tree_error_rendered(client: AsyncClient, fake_helper, login) -> None:
    fake_helper.responses.update({
        "status": {"head": None, "branch": "main", "dirty_paths": ["a.conf"], "rollback": None, "apt_tag_enabled": True},
        "tree": {"ref": "HEAD", "paths": []}, "commits": {"commits": [], "has_more": False},
        "edit_file": HelperError("TREE_DIRTY", "Working tree is dirty", {"paths": ["a.conf"]}),
    })
    await login(client)
    csrf = hidden_csrf((await client.get("/")).text)
    r = await client.post("/files/edit", data={"path": "a.conf", "content": "x", "message": "m", "csrf_token": csrf})
    assert r.status_code == 409 and "a.conf" in r.text
```

- [ ] **Step 2: Run tests to verify failure**

Run: `uv run pytest tests/integration/test_file_actions.py -v` — expected 404/failure.

- [ ] **Step 3: Implement routes, shared workspace renderer, and template forms**

Extract a private `async def render_workspace(request, status_code=200, path=None, tree_ref="HEAD", offset=0, notice=None, error=None) -> HTMLResponse` used by GET `/` and error paths. Forms include hidden CSRF input and `required` where appropriate; message input is optional with a visible default placeholder. Disable edit/restore form controls when `status.rollback` is active.

- [ ] **Step 4: Run tests and checks**

Run: `uv run pytest tests/integration/test_file_actions.py -v` — expected passed.
Run: `uv run ruff check . && uv run mypy` — expected clean.

- [ ] **Step 5: Commit**

```bash
git add src/etckeeper_manager/web/routes/workspace.py src/etckeeper_manager/web/templates/partials/_file.html src/etckeeper_manager/web/templates/partials/_commits.html tests/integration/test_file_actions.py
git commit -m "add edit and restore file UI actions"
```

---

### Task 12: Multi-commit diff UI

**Files:**
- Modify: `web/routes/workspace.py`, `web/templates/workspace.html`, `web/static/style.css`, `web/static/app.js`
- Create: `web/templates/partials/_diff.html`
- Test: `tests/integration/test_diff_ui.py`

**Interfaces:**
- Route `GET /diff` params `path: str | None = None`, `commits: list[str] = Query(default=[])`; requires admin; if `path is None` or `len(commits) < 2`, render `_diff.html` with HTTP 400 and error message `Select a file and at least two commits.`; otherwise call helper `compare` with `{"path": path, "commits": commits}`, parse each section's `patch` with `parse_unified_diff`, render `_diff.html` with `sections` (each includes `kind`, `from_ref`, `to_ref`, `parsed`, `truncated`) status 200.
- `_diff.html` renders combined and step sections with labels, truncation notice, binary notice, and structured lines using classes `diff-add`, `diff-del`, `diff-context`, `diff-hunk`, `diff-meta`, with old/new line numbers; all line text escaped by Jinja autoescape. Add CSS colors: green additions, red deletions, blue hunks, neutral context.

- [ ] **Step 1: Write failing tests**

`tests/integration/test_diff_ui.py`:

```python
from httpx import AsyncClient


PATCH = """diff --git a/a.conf b/a.conf
--- a/a.conf
+++ b/a.conf
@@ -1,2 +1,2 @@
 keep
-old <script>
+new
"""


async def test_compare_renders_combined_and_steps(client: AsyncClient, fake_helper, login) -> None:
    fake_helper.responses["compare"] = {"path": "a.conf", "sections": [
        {"kind": "combined", "from_ref": "a" * 40, "to_ref": "c" * 40, "patch": PATCH, "truncated": False},
        {"kind": "step", "from_ref": "a" * 40, "to_ref": "b" * 40, "patch": PATCH, "truncated": False},
        {"kind": "step", "from_ref": "b" * 40, "to_ref": "c" * 40, "patch": PATCH, "truncated": False},
    ]}
    await login(client)
    r = await client.get("/diff", params=[("path", "a.conf"), ("commits", "a" * 40), ("commits", "b" * 40), ("commits", "c" * 40)])
    assert r.status_code == 200
    assert "Combined" in r.text and r.text.count('class="diff-add"') >= 3
    assert 'class="diff-del"' in r.text and "&lt;script&gt;" in r.text and "<script>" not in r.text
    assert fake_helper.calls[-1] == ("compare", {"path": "a.conf", "commits": ["a" * 40, "b" * 40, "c" * 40]})


async def test_compare_requires_file_and_two_commits(client: AsyncClient, fake_helper, login) -> None:
    await login(client)
    r = await client.get("/diff", params={"path": "a.conf", "commits": ["a" * 40]})
    assert r.status_code == 400 and "at least two commits" in r.text
    assert not any(op == "compare" for op, _ in fake_helper.calls)
```

- [ ] **Step 2: Run tests to verify failure**

Run: `uv run pytest tests/integration/test_diff_ui.py -v` — expected 404/failure.

- [ ] **Step 3: Implement route, template, and CSS**

Render section kinds as headings (`Combined diff` / `Step N`), with links/refs
truncated to 7 chars. Iterate `parsed` diffs and hunks; each line prints old/new
number cells and escaped text. Add `.diff-add { background: #e6ffec; color: #116329; }`,
`.diff-del { background: #ffebe9; color: #82071e; }`,
`.diff-hunk { background: #ddf4ff; color: #0550ae; }` plus monospace/sizing.
`app.js` is a no-op or small helper for later usage.

- [ ] **Step 4: Run tests and checks**

Run: `uv run pytest tests/integration/test_diff_ui.py tests/unit/test_diff.py -v` — expected passed.
Run: `uv run ruff check . && uv run mypy` — expected clean.

- [ ] **Step 5: Commit**

```bash
git add src/etckeeper_manager/web/routes/workspace.py src/etckeeper_manager/web/templates src/etckeeper_manager/web/static tests/integration/test_diff_ui.py
git commit -m "add multi-commit colored diff UI"
```

---

### Task 13: Rollback UI and settings page

**Files:**
- Create: `web/routes/settings.py`, `web/templates/settings.html`, `web/templates/partials/_rollback_banner.html`
- Modify: `web/routes/workspace.py`, `web/routes/__init__.py`, `web/templates/workspace.html`, `web/static/app.js`, `tests/fakes.py` if needed
- Test: `tests/integration/test_rollback_ui.py`, `tests/integration/test_settings_ui.py`

**Interfaces:**
- Workspace rollback routes (all admin+CSRF):
  - `POST /rollback/start` fields `target_ref: str`, `scope: str`, `paths: list[str] = Form(default=[])`, `timeout_minutes: int = Form(15)`: validate scope in `{"files","all"}`, timeout 1–1440, pass `timeout_seconds=timeout_minutes*60` to helper `rollback_start` (for broad pass `paths=None`); success 303 redirect `/` with notice; errors render workspace 400/409.
  - `POST /rollback/end` field `force: bool = Form(False)`: calls `rollback_end`; `HelperError("ROLLBACK_DEVIATIONS")` renders workspace status 409 with deviation paths and a confirm form posting `force=true`; success 303 redirect `/` with notice including `backup_path` if any.
  - `GET /partials/rollback-banner` (admin) calls `status` and returns `_rollback_banner.html`; when `rollback` is not `None`, contains text `Temporary rollback active`, target short SHA, scope, `id="rollback-countdown"` with `data-remaining-seconds="{{ rollback.remaining_seconds }}"`, `data-server-now="{{ rollback.server_now }}"`, and a POST `/rollback/end` form; empty rollback renders an empty/hidden element. Workspace includes banner with `hx-get="/partials/rollback-banner" hx-trigger="load, every 10s" hx-swap="outerHTML"` and app.js updates the countdown every second using `data-remaining-seconds`/`data-server-now`.
  - Workspace includes rollback form `id="rollback-form"` with select `name="target_ref"`, radio/select `name="scope"` (`files`/`all`), number `name="timeout_minutes"` value 15 min 1 max 1440, and submit; controls disabled when `status.rollback` is active. Tree file checkboxes already carry `name="paths"` and `form="rollback-form"`.
- Settings routes:
  - `GET /settings` (admin) calls `get_config` and `status`; renders `settings.html` with fields, choices, readonly VCS, apt tag checkbox checked from `status.apt_tag_enabled`, notice/error.
  - `POST /settings/etckeeper` (admin+CSRF): reads form; builds `values` for all `EDITABLE_KEYS` using `BOOLEAN_KEYS` presence (`"1"`/`"on"` → True; else False) and string values (missing string → `""`); calls helper `update_config` with `{"values": values}`; success 303 `/settings?notice=...`; `HelperError` renders settings with status 400/409 (409 for `TREE_DIRTY`) and error no secrets.
  - `POST /settings/apt-tag` (admin+CSRF): checkbox `enabled` presence; calls helper `set_apt_tag` with `{"enabled": bool}`; 303 `/settings?notice=...`.
- Register settings router in `web/routes/__init__.py`; `create_app` already includes it.

- [ ] **Step 1: Write failing tests**

`tests/integration/test_rollback_ui.py`:

```python
from httpx import AsyncClient
from etckeeper_manager.helper.errors import HelperError
from tests.support import hidden_csrf


STATUS = {"head": {"sha": "a" * 40, "short": "aaaaaaa", "subject": "init", "author_name": "A", "author_email": "a@b", "committed_at": "2026-12-16T00:00:00+00:00", "tags": []}, "branch": "main", "dirty_paths": [], "rollback": {"id": "r1", "target_commit": "b" * 40, "target_short": "bbbbbbb", "scope": "files", "paths": ["a.conf"], "timeout_seconds": 900, "started_at": 100, "expires_at": 1000, "remaining_seconds": 300, "server_now": 700}, "apt_tag_enabled": True}


async def test_rollback_start_and_banner(client: AsyncClient, fake_helper, login) -> None:
    fake_helper.responses.update({
        "status": STATUS, "tree": {"ref": "HEAD", "paths": []}, "commits": {"commits": [], "has_more": False},
        "rollback_start": {"rollback": STATUS["rollback"]},
    })
    await login(client)
    page = await client.get("/")
    csrf = hidden_csrf(page.text)
    assert "Temporary rollback active" in page.text and 'id="rollback-countdown"' in page.text
    r = await client.post("/rollback/start", data={"target_ref": "b" * 40, "scope": "files", "paths": ["a.conf"], "timeout_minutes": "15", "csrf_token": csrf})
    assert r.status_code == 303
    start_call = [p for op, p in fake_helper.calls if op == "rollback_start"][-1]
    assert start_call == {"target_ref": "b" * 40, "scope": "files", "paths": ["a.conf"], "timeout_seconds": 900}


async def test_rollback_end_deviations_require_confirmation(client: AsyncClient, fake_helper, login) -> None:
    calls = {"end": 0}
    def end(params):
        calls["end"] += 1
        if calls["end"] == 1:
            raise HelperError("ROLLBACK_DEVIATIONS", "changed", {"paths": ["a.conf"]})
        return {"backup_path": None}
    fake_helper.responses.update({"status": STATUS, "tree": {"ref": "HEAD", "paths": []}, "commits": {"commits": [], "has_more": False}, "rollback_end": end})
    await login(client)
    csrf = hidden_csrf((await client.get("/")).text)
    r = await client.post("/rollback/end", data={"csrf_token": csrf})
    assert r.status_code == 409 and "a.conf" in r.text and 'value="true"' in r.text
    r = await client.post("/rollback/end", data={"force": "true", "csrf_token": csrf})
    assert r.status_code == 303
```

`tests/integration/test_settings_ui.py`:

```python
from httpx import AsyncClient
from tests.support import hidden_csrf


CONFIG = {"fields": {"VCS": "git", "HIGHLEVEL_PACKAGE_MANAGER": "apt", "LOWLEVEL_PACKAGE_MANAGER": "dpkg", "AVOID_DAILY_AUTOCOMMITS": False, "AVOID_SPECIAL_FILE_WARNING": False, "AVOID_COMMIT_BEFORE_INSTALL": False, "PUSH_REMOTE": "", "GIT_COMMIT_OPTIONS": ""}, "choices": {"HIGHLEVEL_PACKAGE_MANAGER": ["apt", "dnf"], "LOWLEVEL_PACKAGE_MANAGER": ["dpkg", "rpm"]}, "readonly": {"VCS": "git"}}


async def test_settings_render_and_update(client: AsyncClient, fake_helper, login) -> None:
    fake_helper.responses.update({"get_config": CONFIG, "status": {"head": None, "branch": "main", "dirty_paths": [], "rollback": None, "apt_tag_enabled": True}, "update_config": {"changed": True, "sha": "c" * 40}, "set_apt_tag": {"enabled": False}})
    await login(client)
    page = await client.get("/settings")
    assert page.status_code == 200 and "AVOID_DAILY_AUTOCOMMITS" in page.text and "git" in page.text
    csrf = hidden_csrf(page.text)
    r = await client.post("/settings/etckeeper", data={"HIGHLEVEL_PACKAGE_MANAGER": "apt", "LOWLEVEL_PACKAGE_MANAGER": "dpkg", "AVOID_DAILY_AUTOCOMMITS": "1", "PUSH_REMOTE": "", "GIT_COMMIT_OPTIONS": "", "csrf_token": csrf})
    assert r.status_code == 303
    values = [p["values"] for op, p in fake_helper.calls if op == "update_config"][-1]
    assert values["AVOID_DAILY_AUTOCOMMITS"] is True and values["AVOID_SPECIAL_FILE_WARNING"] is False
    r = await client.post("/settings/apt-tag", data={"csrf_token": csrf})
    assert r.status_code == 303
    assert [p for op, p in fake_helper.calls if op == "set_apt_tag"][-1] == {"enabled": False}
```

- [ ] **Step 2: Run tests to verify failure**

Run: `uv run pytest tests/integration/test_rollback_ui.py tests/integration/test_settings_ui.py -v` — expected failures/404.

- [ ] **Step 3: Implement rollback/settings routes, templates, and countdown script**

Add banner partial to workspace template before panes, and add the
`id="rollback-form"` form so tree checkboxes submit with it. Use Jinja conditionals
for active rollback and disabled controls. `app.js` reads
`#rollback-countdown` duration from `data-remaining-seconds` and decrements
each second (floor at 0, display `M:SS`), updating on `htmx:afterSwap`. The
deviation confirmation form includes hidden `force="true"` and CSRF. Settings
template renders `select` for choices, checkboxes for booleans, text inputs for
strings, readonly VCS field, two separate forms. Style additions for banner,
danger button, settings form.

- [ ] **Step 4: Run tests and checks**

Run: `uv run pytest tests/integration/test_rollback_ui.py tests/integration/test_settings_ui.py -v` — expected passed.
Run: `uv run pytest` — expected full suite passed.
Run: `uv run ruff check . && uv run mypy` — expected clean.

- [ ] **Step 5: Commit**

```bash
git add src/etckeeper_manager/web/routes src/etckeeper_manager/web/templates src/etckeeper_manager/web/static tests/integration/test_rollback_ui.py tests/integration/test_settings_ui.py
git commit -m "add rollback controls and settings UI"
```

---

### Task 14: Install assets, installer script, and documentation

**Files:**
- Create: `packaging/hooks/pre-commit.d/05rollback-guard`, `packaging/hooks/pre-install.d/05rollback-guard`, `packaging/hooks/pre-install.d/90manager-record-head`, `packaging/hooks/post-install.d/90manager-tag-apt`, `packaging/systemd/etckeeper-manager.service`, `packaging/systemd/etckeeper-manager-rollback.service`, `packaging/systemd/etckeeper-manager-rollback.timer`, `scripts/install.py`
- Modify: `README.md`, `.env.example`, `.gitignore` (if needed)
- Test: `tests/unit/test_install_assets.py`

**Interfaces:**
- Hook scripts are executable `/bin/sh` wrappers calling
  `/usr/local/libexec/etckeeper-manager-helper` with the matching internal arg:
  - pre-commit guard: `exec /usr/local/libexec/etckeeper-manager-helper --guard-commit`
  - pre-install guard: `exec /usr/local/libexec/etckeeper-manager-helper --guard-apt`
  - pre-install record: calls `--record-apt-head` with `|| true`
  - post-install tag: calls `--tag-apt` with `|| true`
- Systemd app unit: `User=etckeeper-manager`, `Group=etckeeper-manager`,
  `Environment=ETCKEEPER_MANAGER_CONFIG=/etc/etckeeper-manager/config.toml`,
  `ExecStart=/opt/etckeeper-manager/.venv/bin/etckeeper-manager`,
  `Restart=on-failure`, `WorkingDirectory=/opt/etckeeper-manager`; must not set
  `NoNewPrivileges=true` (would break sudo helper access).
- Systemd rollback unit `etckeeper-manager-rollback.service`:
  `Type=oneshot`, `User=root`,
  `ExecStart=/usr/local/libexec/etckeeper-manager-helper --reap`; timer:
  `OnBootSec=2s`, `OnUnitActiveSec=15s`, `AccuracySec=1s`, `Unit=etckeeper-manager-rollback.service`,
  `WantedBy=timers.target`.
- `scripts/install.py` stdlib-only (Python 3.11 compatible) functions:
  - `hash_password(password: str) -> str` format-compatible with app `core.auth`.
  - `render_config_toml(*, username: str, password_hash: str, session_secret: str, host: str = "0.0.0.0", port: int = 8080, cookie_secure: bool = False, session_max_age_seconds: int = 43200) -> str`
  - `sudoers_line() -> str` returning `etckeeper-manager ALL=(root) NOPASSWD: /usr/local/libexec/etckeeper-manager-helper ""\n`
  - `main(argv: Sequence[str] | None = None) -> int`.
  - Behavior: must be root; checks `etckeeper`, `git`, `/etc/.git`, `/etc/etckeeper/etckeeper.conf`; creates system user `etckeeper-manager`; preserves existing config unless `--reset-admin` or generating new (prompts username with default `admin`, password via getpass, min length 12, confirms); writes `/etc/etckeeper-manager/config.toml` `0640 root:etckeeper-manager`; copies app source + `pyproject.toml` + `uv.lock` to `/opt/etckeeper-manager` (root-owned) and runs `uv sync --frozen --no-dev --project /opt/etckeeper-manager` using `UV_BIN` env or `shutil.which("uv")` or `SUDO_USER` home's `.local/bin/uv`; copies helper package to `/usr/local/lib/etckeeper-manager/` and writes `/usr/local/libexec/etckeeper-manager-helper` wrapper (root-owned, 0755) invoking `/usr/bin/python3`; installs sudoers drop-in validated with `visudo -cf`; installs hooks/systemd units/tmpfiles entry `/etc/tmpfiles.d/etckeeper-manager.conf` (`d /run/etckeeper-manager 0700 root root -`); creates `/var/lib/etckeeper-manager` `0700 root:root`; `systemctl daemon-reload`, enables/starts app and rollback timer, runs rollback service once; never chmod/chown `/etc/.git` or `/etc/.etckeeper`.
  - README documents install command, LAN URL/firewall, admin login, rollback timeout/reboot limitation, recovery backups, no `/etc/.git` permission changes, dev/test commands.
- Test `tests/unit/test_install_assets.py`: imports `scripts/install.py` via `importlib.util`, tests `hash_password` verifies with `core.auth.verify_password`, `render_config_toml` contains sections/values, `sudoers_line` exact, hook file contents/executable bits, systemd unit strings, and no `/etc/.git` permission commands in installer source.

- [ ] **Step 1: Write failing tests**

`tests/unit/test_install_assets.py`:

```python
import importlib.util, os, re
from pathlib import Path
from etckeeper_manager.core.auth import verify_password


ROOT = Path(__file__).resolve().parents[2]


def _install_module():
    spec = importlib.util.spec_from_file_location("install_script", ROOT / "scripts" / "install.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_install_chrome_and_config() -> None:
    mod = _install_module()
    encoded = mod.hash_password("a-long-password")
    assert verify_password("a-long-password", encoded)
    assert mod.sudoers_line() == 'etckeeper-manager ALL=(root) NOPASSWD: /usr/local/libexec/etckeeper-manager-helper ""\n'
    toml = mod.render_config_toml(username="admin", password_hash=encoded, session_secret="s" * 32)
    assert "[admin]" in toml and 'username = "admin"' in toml and "[app]" in toml


def test_hook_and_systemd_assets() -> None:
    assert "--guard-commit" in (ROOT / "packaging/hooks/pre-commit.d/05rollback-guard").read_text()
    guard_apt = (ROOT / "packaging/hooks/pre-install.d/05rollback-guard").read_text()
    assert "--guard-apt" in guard_apt and "|| true" not in guard_apt
    record = ROOT / "packaging/hooks/pre-install.d/90manager-record-head"
    tag = ROOT / "packaging/hooks/post-install.d/90manager-tag-apt"
    assert "--record-apt-head" in record.read_text() and os.access(record, os.X_OK)
    assert "--tag-apt" in tag.read_text() and os.access(tag, os.X_OK)
    assert os.access(ROOT / "packaging/hooks/pre-commit.d/05rollback-guard", os.X_OK)
    app_unit = (ROOT / "packaging/systemd/etckeeper-manager.service").read_text()
    assert "User=etckeeper-manager" in app_unit and "NoNewPrivileges=true" not in app_unit
    timer = (ROOT / "packaging/systemd/etckeeper-manager-rollback.timer").read_text()
    assert "OnBootSec=2s" in timer and "OnUnitActiveSec=15s" in timer
    installer = (ROOT / "scripts/install.py").read_text()
    assert not re.search(r"chmod[^\n]*/etc/\.git", installer)
    assert not re.search(r"chown[^\n]*/etc/\.(git|etckeeper)", installer)
```

- [ ] **Step 2: Run test to verify failure**

Run: `uv run pytest tests/unit/test_install_assets.py -v` — expected `FileNotFoundError`.

- [ ] **Step 3: Create assets, installer, and README**

Write the hook/systemd files exactly as specified and `chmod +x` all hook
scripts. Implement installer in
Python 3.11-compatible stdlib style; use `subprocess.run(argv, check=True)` with
no shell for external commands; use `os.chown`/`os.chmod` and `shutil.copy2`;
preserve existing admin config unless reset; prompt with `getpass.getpass`;
print a summary of installed units and LAN URL. Update `.env.example` to point
at `ETCKEEPER_MANAGER_CONFIG` for local development and `README.md` with
installation, usage, security notes, timeout/recovery behavior, and tests.

- [ ] **Step 4: Run all tests and checks**

Run:

```bash
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run mypy
```

Expected: all tests pass, lint/format/type checks clean.

- [ ] **Step 5: Commit**

```bash
git add packaging scripts/install.py README.md .env.example .gitignore tests/unit/test_install_assets.py
git commit -m "add install assets, installer and documentation"
```
