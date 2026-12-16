from pathlib import Path

import pytest

from etckeeper_manager.helper.errors import HelperError
from etckeeper_manager.helper.service import HelperPaths, HelperService
from tests.support import git, init_repo, make_stub_etckeeper


def _service(tmp_path: Path) -> tuple[Path, Path, HelperService]:
    repo = init_repo(tmp_path / "etc")
    (repo / "etckeeper").mkdir()
    conf = repo / "etckeeper" / "etckeeper.conf"
    conf.write_text(
        'VCS="git"\nHIGHLEVEL_PACKAGE_MANAGER=apt\nLOWLEVEL_PACKAGE_MANAGER=dpkg\n'
    )
    (repo / "a.conf").write_text("one\n")
    git(repo, "add", "--all")
    git(repo, "commit", "-m", "base")
    stub = make_stub_etckeeper(tmp_path / "etckeeper-bin")
    return (
        repo,
        conf,
        HelperService(
            HelperPaths(
                etc_dir=repo,
                state_dir=tmp_path / "state",
                run_dir=tmp_path / "run",
                etckeeper_bin=str(stub),
            )
        ),
    )


def test_edit_restore_compare_and_config(tmp_path: Path) -> None:
    repo, conf, svc = _service(tmp_path)
    head = svc.handle("status", {})["head"]
    assert isinstance(head, dict)
    old = head["sha"]
    edited = svc.handle(
        "edit_file", {"path": "a.conf", "content": "two\n", "message": "edit"}
    )
    assert edited["sha"] != old
    diff = svc.handle("compare", {"path": "a.conf", "commits": [old, edited["sha"]]})
    sections = diff["sections"]
    assert isinstance(sections, list)
    assert len(sections) == 2 and sections[0]["kind"] == "combined"
    assert "+two" in sections[0]["patch"]
    restored = svc.handle(
        "restore_file",
        {"path": "a.conf", "source_ref": old, "message": "restore"},
    )
    assert (repo / "a.conf").read_text() == "one\n" and restored["sha"]
    updated = svc.handle("update_config", {"values": {"AVOID_DAILY_AUTOCOMMITS": True}})
    assert updated["changed"] is True
    assert "AVOID_DAILY_AUTOCOMMITS=1" in conf.read_text()


def test_dirty_tree_and_rollback_blocks_mutations(tmp_path: Path) -> None:
    repo, _conf, svc = _service(tmp_path)
    old_head = svc.handle("status", {})["head"]
    assert isinstance(old_head, dict)
    old = old_head["sha"]
    (repo / "a.conf").write_text("two\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "two")
    new_head = svc.handle("status", {})["head"]
    assert isinstance(new_head, dict)
    target = new_head["sha"]
    svc.handle(
        "rollback_start",
        {
            "target_ref": old,
            "scope": "all",
            "paths": None,
            "timeout_seconds": 60,
        },
    )
    with pytest.raises(HelperError) as exc:
        svc.handle(
            "edit_file",
            {"path": "a.conf", "content": "x", "message": "x"},
        )
    assert exc.value.code == "ROLLBACK_ACTIVE"
    with pytest.raises(HelperError):
        svc.handle(
            "rollback_start",
            {
                "target_ref": target,
                "scope": "all",
                "paths": None,
                "timeout_seconds": 60,
            },
        )


def test_update_config_requires_clean_tree_and_restores_on_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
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
