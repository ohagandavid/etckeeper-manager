import json
import os
from pathlib import Path

import pytest

from etckeeper_manager.helper.errors import HelperError
from etckeeper_manager.helper.etckeeper import EtckeeperRunner
from etckeeper_manager.helper.git import GitRepo
from etckeeper_manager.helper.rollback import RollbackManager
from tests.support import git, init_repo, make_stub_etckeeper


class Clock:
    def __init__(self) -> None:
        self.t = 1_800_000_000.0

    def __call__(self) -> float:
        return self.t


def _setup(
    tmp_path: Path,
) -> tuple[Path, GitRepo, RollbackManager, Clock, str, str]:
    repo = init_repo(tmp_path / "etc")
    (repo / "a").write_text("base-a\n")
    (repo / "b").write_text("base-b\n")
    (repo / ".etckeeper").write_text("maybe chmod 0600 'a'\n")
    git(repo, "add", "--all")
    git(repo, "commit", "-m", "base")
    old = GitRepo(repo).head_sha()
    (repo / "a").write_text("target-a\n")
    (repo / "c").write_text("target-c\n")
    (repo / "b").unlink()
    (repo / ".etckeeper").write_text(
        "maybe chmod 0640 'a'\nmaybe chmod 0644 'c'\nmkdir -p 'newdir'\n"
    )
    git(repo, "add", "--all")
    git(repo, "commit", "-m", "target")
    target = GitRepo(repo).head_sha()
    git(repo, "checkout", "-q", old)
    stub = make_stub_etckeeper(tmp_path / "etckeeper")
    g = GitRepo(repo)
    e = EtckeeperRunner(repo, bin=str(stub))
    clock = Clock()
    rm = RollbackManager(g, e, repo, tmp_path / "state", now=clock)
    return repo, g, rm, clock, old, target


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
    assert (repo / "a").read_text() == "base-a\n" and (
        repo / "b"
    ).read_text() == "base-b\n"
    assert not (repo / "c").exists() and not (repo / "newdir").exists()
    assert g.dirty_paths() == []
    assert g.head_sha() == base and rm.read_state() is None


def test_targeted_and_timeout_survives_new_manager(tmp_path: Path) -> None:
    repo, g, rm, clock, base, target = _setup(tmp_path)
    rm.start(target, "files", ["a"], 60)
    assert (repo / "a").read_text() == "target-a\n"
    assert (repo / "b").read_text() == "base-b\n"
    clock.t += 61
    rm2 = RollbackManager(
        g,
        EtckeeperRunner(repo, bin=str(tmp_path / "etckeeper")),
        repo,
        tmp_path / "state",
        now=clock,
    )
    assert rm2.guard() is None
    assert rm2.read_state() is None
    assert (repo / "a").read_text() == "base-a\n"


def test_deviations_require_force_and_are_backed_up(tmp_path: Path) -> None:
    repo, g, rm, clock, base, target = _setup(tmp_path)
    rm.start(target, "all", None, 900)
    (repo / "a").write_text("external edit\n")
    (repo / "untracked").write_text("keep me\n")
    with pytest.raises(HelperError) as exc:
        rm.end()
    assert exc.value.code == "ROLLBACK_DEVIATIONS"
    assert exc.value.details["paths"] == ["a"]
    backup = rm.end(force=True)
    assert backup and Path(backup).is_dir()
    saved = json.loads((Path(backup) / "recovery.json").read_text())
    assert "a" in saved["paths"]
    assert (repo / "a").read_text() == "base-a\n"
    assert (Path(backup) / "files" / "a").read_text() == "external edit\n"
    assert (repo / "untracked").read_text() == "keep me\n"


@pytest.mark.parametrize("scope", ["all", "files"])
@pytest.mark.parametrize("link", [False, True])
def test_start_preflights_ignored_collision(
    tmp_path: Path, scope: str, link: bool
) -> None:
    repo, g, rm, _, base, target = _setup(tmp_path)
    (repo / ".git/info/exclude").write_text("/c\n")
    collision = repo / "c"
    if link:
        collision.symlink_to("absent")
    else:
        collision.write_text("private\n")
    assert g.dirty_paths() == []
    original_inode = (repo / "a").stat().st_ino
    with pytest.raises(HelperError) as exc:
        rm.start(target, scope, ["a", "c"], 60)
    assert exc.value.code == "TREE_DIRTY"
    assert exc.value.details["paths"] == ["c"]
    assert (repo / "a").stat().st_ino == original_inode
    assert g.head_sha() == base and rm.read_state() is None
    if link:
        assert collision.readlink() == Path("absent")
    else:
        assert collision.read_text() == "private\n"


def test_timeout_leaves_unrelated_changes_in_place(tmp_path: Path) -> None:
    repo, g, rm, clock, base, target = _setup(tmp_path)
    rm.start(target, "files", ["a"], 60)
    (repo / "b").write_text("unrelated edit\n")
    (repo / "fresh").write_text("new file\n")
    clock.t += 61
    assert rm.reap() is None
    assert (repo / "a").read_text() == "base-a\n"
    assert (repo / "b").read_text() == "unrelated edit\n"
    assert (repo / "fresh").read_text() == "new file\n"
    assert g.head_sha() == base and rm.read_state() is None


def test_broad_end_keeps_files_unhidden_by_overlay(tmp_path: Path) -> None:
    repo, g, rm, _, _, target = _setup(tmp_path)
    (repo / ".gitignore").write_text("secret\n")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-m", "ignore secret")
    (repo / "secret").write_text("private\n")
    rm.start(target, "all", None, 60)
    assert "secret" in g.dirty_paths()
    assert rm.end() is None
    assert (repo / "secret").read_text() == "private\n"
    assert g.dirty_paths() == []


def test_failed_start_keeps_state_when_recovery_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, _, rm, _, _, target = _setup(tmp_path)

    def fail(*args: object) -> None:
        raise OSError("write failed")

    with monkeypatch.context() as patch:
        patch.setattr("etckeeper_manager.helper.rollback.apply_metadata", fail)
        with pytest.raises(HelperError) as exc:
            rm.start(target, "files", ["a"], 60)
    assert exc.value.code == "ROLLBACK_APPLY_FAILED"
    assert rm.read_state() is not None and rm.guard() is not None
    rm.end(force=True)
    assert (repo / "a").read_text() == "base-a\n"
    assert rm.read_state() is None


def test_no_overwrite_when_backup_is_impossible(tmp_path: Path) -> None:
    repo, _, rm, clock, _, target = _setup(tmp_path)
    rm.start(target, "files", ["c"], 60)
    (repo / "c").unlink()
    os.mkfifo(repo / "c")
    clock.t += 61
    with pytest.raises(HelperError) as exc:
        rm.reap()
    assert exc.value.code == "ROLLBACK_BACKUP_FAILED"
    assert (repo / "c").is_fifo()
    assert rm.read_state() is not None


def test_changed_head_blocks_restore(tmp_path: Path) -> None:
    repo, _, rm, _, _, target = _setup(tmp_path)
    rm.start(target, "files", ["a"], 60)
    git(repo, "commit", "--allow-empty", "-m", "external commit")
    with pytest.raises(HelperError) as exc:
        rm.end(force=True)
    assert exc.value.code == "ROLLBACK_RESTORE_FAILED"
    assert (repo / "a").read_text() == "target-a\n"
    assert rm.read_state() is not None


def test_failed_start_preserves_existing_untracked_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, _, rm, _, _, target = _setup(tmp_path)
    (repo / "newdir").mkdir()

    def fail(*args: object) -> None:
        raise OSError("write failed")

    monkeypatch.setattr("etckeeper_manager.helper.rollback.apply_metadata", fail)
    with pytest.raises(HelperError):
        rm.start(target, "all", None, 60)
    assert (repo / "newdir").is_dir()
