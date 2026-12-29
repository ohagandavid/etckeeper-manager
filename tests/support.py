"""Shared test helpers for temporary Git repositories and stub etckeeper."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path


def _git_env() -> dict[str, str]:
    env = os.environ.copy()
    env["LC_ALL"] = "C"
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def git(repo: Path, *args: str) -> str:
    """Run git in repo and return stdout, raising on failure."""
    completed = subprocess.run(
        ["git", *args],
        cwd=repo,
        env=_git_env(),
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout


def init_repo(path: Path) -> Path:
    """Initialize an empty Git repository with local test identity."""
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "user.name", "Test User")
    git(path, "config", "user.email", "test@example.com")
    return path


def hidden_csrf(html: str) -> str:
    """Extract the first csrf_token hidden input value from rendered HTML."""
    input_pattern = re.compile(r'<input[^>]*name="csrf_token"[^>]*>', re.IGNORECASE)
    value_pattern = re.compile(r'value="([^"]*)"', re.IGNORECASE)
    for tag in input_pattern.findall(html):
        match = value_pattern.search(tag)
        if match:
            return match.group(1)
    raise AssertionError("No csrf_token hidden input found in HTML")


def make_stub_etckeeper(path: Path) -> Path:
    """Create an executable stub etckeeper that stages and commits."""
    path.write_text(
        "#!/bin/sh\n"
        'if [ "${STUB_ETCKEEPER_FAIL:-0}" = "1" ]; then\n'
        '  if [ "${STUB_ETCKEEPER_TOUCH_METADATA:-0}" = "1" ] '
        "&& [ -f .etckeeper ]; then\n"
        '    echo "# stub metadata change before failed commit" '
        ">> .etckeeper\n"
        "  fi\n"
        "  git add --all || true\n"
        '  echo "stub etckeeper failure" >&2\n'
        "  exit 1\n"
        "fi\n"
        '[ "$1" = commit ] && [ "$2" = -d ] && [ "$4" = --stdin ] || exit 2\n'
        'cd "$3" || exit 2\n'
        "git add --all && git commit -F -\n"
    )
    path.chmod(0o755)
    return path
