"""etckeeper commit runner with fixed commit identity."""

from __future__ import annotations

import os
import socket
import subprocess
from pathlib import Path

from etckeeper_manager.helper.errors import HelperError
from etckeeper_manager.helper.git import GitRepo

MAX_COMMIT_MESSAGE = 2000

_SANITIZED_KEYS = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_NAMESPACE",
    "GIT_CEILING_DIRECTORIES",
)


class EtckeeperRunner:
    """Run etckeeper commits for one /etc repository."""

    def __init__(
        self,
        root: Path,
        bin: str = "etckeeper",
        hostname: str | None = None,
    ) -> None:
        self.root = root
        self.bin = bin
        self.hostname = hostname or socket.gethostname() or "localhost"

    def commit(self, message: str) -> str:
        """Commit current changes through etckeeper and return the new HEAD."""
        if (
            not message
            or "\x00" in message
            or not message.strip()
            or len(message) > MAX_COMMIT_MESSAGE
        ):
            raise HelperError(
                "INVALID_MESSAGE",
                "Commit message must be non-empty and at most 2000 characters",
            )
        env = os.environ.copy()
        for key in _SANITIZED_KEYS:
            env.pop(key, None)
        env["LC_ALL"] = "C"
        env["GIT_TERMINAL_PROMPT"] = "0"
        email = f"etckeeper-manager@{self.hostname}"
        env["GIT_AUTHOR_NAME"] = "etckeeper-manager"
        env["GIT_AUTHOR_EMAIL"] = email
        env["GIT_COMMITTER_NAME"] = "etckeeper-manager"
        env["GIT_COMMITTER_EMAIL"] = email
        try:
            completed = subprocess.run(
                [self.bin, "commit", "-d", str(self.root.resolve()), "--stdin"],
                input=message,
                encoding="utf-8",
                errors="replace",
                cwd=self.root,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
        except FileNotFoundError as exc:
            raise HelperError(
                "COMMIT_FAILED", "etckeeper executable not found"
            ) from exc
        except OSError as exc:
            raise HelperError(
                "COMMIT_FAILED", f"Failed to run etckeeper: {exc}"
            ) from exc
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "").strip()
            raise HelperError(
                "COMMIT_FAILED",
                detail or f"etckeeper commit failed ({completed.returncode})",
                {"returncode": completed.returncode},
            )
        try:
            return GitRepo(self.root).head_sha()
        except HelperError as exc:
            raise HelperError(
                "COMMIT_FAILED",
                f"Commit succeeded but HEAD could not be read: {exc.message}",
            ) from exc
