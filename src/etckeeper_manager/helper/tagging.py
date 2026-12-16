"""Apt-run tagging toggle and post-install tag creation logic."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from etckeeper_manager.helper.errors import HelperError
from etckeeper_manager.helper.git import GitRepo


def _flag_file(state_dir: Path) -> Path:
    return state_dir / "apt-tag.enabled"


def apt_tag_enabled(state_dir: Path) -> bool:
    """Return whether apt tagging is enabled (missing flag means enabled)."""
    try:
        raw = _flag_file(state_dir).read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return True
    return raw != "0"


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor, temp_name = tempfile.mkstemp(prefix=".apt-tag-", dir=path.parent)
    temp_path = Path(temp_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_path, 0o600)
        os.replace(temp_path, path)
    except OSError as exc:
        try:
            temp_path.unlink()
        except FileNotFoundError:
            pass
        raise HelperError(
            "STATE_WRITE_FAILED", f"Failed to write {path.name}: {exc}"
        ) from exc
    except Exception:
        try:
            temp_path.unlink()
        except FileNotFoundError:
            pass
        raise


def set_apt_tag_enabled(state_dir: Path, enabled: bool) -> None:
    """Persist the apt tagging toggle."""
    _atomic_write_text(_flag_file(state_dir), "1\n" if enabled else "0\n")


class AptTagger:
    """Record HEAD before apt and tag a new commit after apt."""

    def __init__(
        self,
        git: GitRepo,
        state_dir: Path,
        run_dir: Path,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.git = git
        self.state_dir = state_dir
        self.run_dir = run_dir
        self._now: Callable[[], datetime] = now or datetime.now

    def head_file(self) -> Path:
        return self.run_dir / "apt-head"

    def record_head(self) -> str | None:
        if not apt_tag_enabled(self.state_dir):
            return None
        head = self.git.head_sha()
        head_path = self.head_file()
        self.run_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        _atomic_write_text(head_path, f"{head}\n")
        return head

    def tag_after_run(self) -> str | None:
        head_path = self.head_file()
        try:
            if not apt_tag_enabled(self.state_dir):
                return None
            try:
                recorded = head_path.read_text(encoding="utf-8").strip()
            except FileNotFoundError:
                return None
            if not recorded:
                return None
            current = self.git.head_sha()
            if current == recorded:
                return None
            stamp = self._now().strftime("%Y%m%d-%H%M%S")
            base_name = f"apt-{stamp}"
            candidate = base_name
            suffix = 2
            while self.git.tag_exists(candidate):
                candidate = f"{base_name}-{suffix}"
                suffix += 1
            message = self.git.commit_message(current)
            self.git.create_tag(candidate, current, message)
            return candidate
        finally:
            try:
                head_path.unlink()
            except FileNotFoundError:
                pass
