from pathlib import Path

import pytest

from etckeeper_manager.helper.errors import HelperError
from etckeeper_manager.helper.etckeeper import EtckeeperRunner
from etckeeper_manager.helper.files import edit_file, restore_file
from etckeeper_manager.helper.git import GitRepo
from tests.support import git, init_repo, make_stub_etckeeper


def _setup(tmp_path: Path) -> tuple[Path, GitRepo, EtckeeperRunner]:
    repo = init_repo(tmp_path / "etc")
    (repo / "a.conf").write_text("one\n")
    (repo / ".etckeeper").write_text("maybe chmod 0640 'a.conf'\n")
    git(repo, "add", "--all")
    git(repo, "commit", "-m", "base")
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


def test_edit_commit_failure_restores_original(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, g, e = _setup(tmp_path)
    monkeypatch.setenv("STUB_ETCKEEPER_FAIL", "1")
    with pytest.raises(HelperError):
        edit_file(g, e, repo, "a.conf", "bad\n", "edit")
    assert (repo / "a.conf").read_text() == "one\n"
    assert g.dirty_paths() == []


def test_edit_commit_failure_restores_etckeeper_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, g, e = _setup(tmp_path)
    before_metadata = (repo / ".etckeeper").read_text()
    monkeypatch.setenv("STUB_ETCKEEPER_FAIL", "1")
    monkeypatch.setenv("STUB_ETCKEEPER_TOUCH_METADATA", "1")
    with pytest.raises(HelperError):
        edit_file(g, e, repo, "a.conf", "bad\n", "edit")
    assert (repo / ".etckeeper").read_text() == before_metadata
    assert (repo / "a.conf").read_text() == "one\n"
    assert g.dirty_paths() == []


def test_restore_commit_failure_restores_etckeeper_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, g, e = _setup(tmp_path)
    old = g.head_sha()
    (repo / "a.conf").write_text("two\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "two")
    before_metadata = (repo / ".etckeeper").read_text()
    monkeypatch.setenv("STUB_ETCKEEPER_FAIL", "1")
    monkeypatch.setenv("STUB_ETCKEEPER_TOUCH_METADATA", "1")
    with pytest.raises(HelperError):
        restore_file(g, e, repo, "a.conf", old, "restore")
    assert (repo / "a.conf").read_text() == "two\n"
    assert (repo / ".etckeeper").read_text() == before_metadata
    assert g.dirty_paths() == []


def test_restore_deleted_file_and_failure_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, g, e = _setup(tmp_path)
    old = g.head_sha()
    (repo / "a.conf").unlink()
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "delete")
    monkeypatch.setenv("STUB_ETCKEEPER_FAIL", "1")
    with pytest.raises(HelperError):
        restore_file(g, e, repo, "a.conf", old, "restore")
    assert not (repo / "a.conf").exists() and g.dirty_paths() == []
    monkeypatch.delenv("STUB_ETCKEEPER_FAIL")
    sha = restore_file(g, e, repo, "a.conf", old, "restore deleted")
    assert (repo / "a.conf").read_text() == "one\n"
    assert g.head_sha() == sha and g.dirty_paths() == []


def test_edit_refuses_dirty_or_non_text(tmp_path: Path) -> None:
    repo, g, e = _setup(tmp_path)
    (repo / "a.conf").write_text("dirty\n")
    with pytest.raises(HelperError):
        edit_file(g, e, repo, "a.conf", "x", "edit")
    (repo / "a.conf").write_text("one\n")
    (repo / "link").symlink_to("a.conf")
    git(repo, "add", "link")
    git(repo, "commit", "-m", "link")
    with pytest.raises(HelperError):
        edit_file(g, e, repo, "link", "x", "edit")
