import json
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
    assert set(exc.value.details["paths"]) >= {"a", "untracked"}
    backup = rm.end(force=True)
    assert backup and Path(backup).is_dir()
    saved = json.loads((Path(backup) / "recovery.json").read_text())
    assert "a" in saved["paths"]
    assert (repo / "a").read_text() == "base-a\n"
    assert not (repo / "untracked").exists()
