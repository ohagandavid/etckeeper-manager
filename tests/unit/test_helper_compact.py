from pathlib import Path

import pytest

from etckeeper_manager.helper.errors import HelperError
from etckeeper_manager.helper.git import GitRepo
from etckeeper_manager.helper.service import HelperPaths, HelperService
from tests.support import git, init_repo, make_stub_etckeeper


def _repo_with_history(
    tmp_path: Path, count: int = 5
) -> tuple[Path, list[str], list[str]]:
    repo = init_repo(tmp_path / "etc")
    trees: list[str] = []
    shas: list[str] = []
    for index in range(1, count + 1):
        (repo / "a.conf").write_text(f"{index}\n")
        (repo / "extra.conf").write_text(f"extra {index}\n")
        git(repo, "add", "--all")
        git(repo, "commit", "-m", f"commit {index}")
        shas.append(git(repo, "rev-parse", "HEAD").strip())
        trees.append(git(repo, "rev-parse", "HEAD^{tree}").strip())
    return repo, shas, trees


def _service(tmp_path: Path, repo: Path) -> HelperService:
    return HelperService(
        HelperPaths(
            etc_dir=repo,
            state_dir=tmp_path / "state",
            run_dir=tmp_path / "run",
            etckeeper_bin=str(make_stub_etckeeper(tmp_path / "etckeeper-bin")),
        )
    )


def test_compact_combines_commits_older_than_selected(tmp_path: Path) -> None:
    repo, shas, trees = _repo_with_history(tmp_path)
    git(repo, "tag", "light-old", shas[0])
    git(
        repo,
        "tag",
        "-a",
        "annotated-old",
        "-m",
        (
            "annotated old\n"
            "-----BEGIN PGP SIGNATURE-----\n"
            "fake\n"
            "-----END PGP SIGNATURE-----"
        ),
        shas[1],
    )
    git(repo, "tag", "-a", "annotated-kept", "-m", "annotated kept", shas[3])
    original_tag = git(repo, "rev-parse", "annotated-old").strip()
    svc = _service(tmp_path, repo)

    result = svc.handle("compact", {"target_ref": shas[3]})

    recovery = f"refs/etckeeper-manager/compaction/{shas[4]}"
    assert git(repo, "rev-parse", f"{recovery}/head").strip() == shas[4]
    assert git(repo, "rev-parse", f"{recovery}/tags/light-old").strip() == shas[0]
    assert (
        git(repo, "rev-parse", f"{recovery}/tags/annotated-old").strip() == original_tag
    )
    assert result["changed"] is True
    assert result["combined_count"] == 3
    assert result["rewritten_count"] == 2
    assert result["old_head"] == shas[4]
    assert result["new_head"] != shas[4]
    assert result["updated_tags"] == ["annotated-kept", "annotated-old", "light-old"]
    combined_sha = result["combined_sha"]
    new_head = result["new_head"]
    assert isinstance(combined_sha, str) and isinstance(new_head, str)
    assert git(repo, "rev-parse", "HEAD").strip() == new_head
    assert git(repo, "rev-parse", "HEAD^{tree}").strip() == trees[4]
    assert git(repo, "status", "--porcelain") == ""
    assert (repo / "a.conf").read_text() == "5\n"

    subjects = git(repo, "log", "--reverse", "--format=%s").splitlines()
    assert subjects == ["Compact history of 3 commits", "commit 4", "commit 5"]
    parents = git(repo, "rev-list", "--parents", "-n", "1", combined_sha).split()
    assert parents == [combined_sha]
    target_new = git(repo, "rev-parse", "HEAD~1").strip()
    assert git(repo, "rev-parse", f"{target_new}^{{tree}}").strip() == trees[3]
    assert git(repo, "rev-parse", "HEAD~1^").strip() == combined_sha

    assert git(repo, "cat-file", "-t", "light-old").strip() == "commit"
    assert git(repo, "rev-parse", "light-old").strip() == combined_sha
    assert git(repo, "cat-file", "-t", "annotated-old").strip() == "tag"
    assert git(repo, "rev-parse", "annotated-old^{commit}").strip() == combined_sha
    annotated_old = git(repo, "cat-file", "-p", "annotated-old")
    assert "annotated old" in annotated_old
    assert "BEGIN PGP SIGNATURE" not in annotated_old
    assert git(repo, "cat-file", "-t", "annotated-kept").strip() == "tag"
    assert git(repo, "rev-parse", "annotated-kept^{commit}").strip() == target_new
    assert "annotated kept" in git(repo, "cat-file", "-p", "annotated-kept")


def test_compact_noop_when_fewer_than_two_older_commits(tmp_path: Path) -> None:
    repo, shas, _trees = _repo_with_history(tmp_path, count=3)
    svc = _service(tmp_path, repo)
    for target in (shas[0], shas[1]):
        result = svc.handle("compact", {"target_ref": target})
        assert result["changed"] is False
        assert result["new_head"] == shas[2]
        assert git(repo, "rev-parse", "HEAD").strip() == shas[2]


def test_compact_rejects_dirty_tree_and_active_rollback(tmp_path: Path) -> None:
    repo, shas, _trees = _repo_with_history(tmp_path, count=4)
    svc = _service(tmp_path, repo)
    (repo / "a.conf").write_text("dirty\n")
    with pytest.raises(HelperError) as exc:
        svc.handle("compact", {"target_ref": shas[3]})
    assert exc.value.code == "TREE_DIRTY"
    assert git(repo, "rev-parse", "HEAD").strip() == shas[3]

    (repo / "a.conf").write_text("4\n")
    svc.handle(
        "rollback_start",
        {
            "target_ref": shas[1],
            "scope": "all",
            "paths": None,
            "timeout_seconds": 60,
        },
    )
    with pytest.raises(HelperError) as exc:
        svc.handle("compact", {"target_ref": shas[3]})
    assert exc.value.code == "ROLLBACK_ACTIVE"


def test_compact_rejects_detached_head_and_merge_history(tmp_path: Path) -> None:
    repo, shas, _trees = _repo_with_history(tmp_path, count=4)
    repo_git = GitRepo(repo)
    git(repo, "checkout", "--quiet", "--detach", shas[3])
    with pytest.raises(HelperError) as exc:
        repo_git.compact_history(shas[3])
    assert exc.value.code == "DETACHED_HEAD"
    git(repo, "checkout", "--quiet", "main")

    git(repo, "checkout", "--quiet", "-b", "side", shas[1])
    (repo / "side.conf").write_text("side\n")
    git(repo, "add", "--all")
    git(repo, "commit", "-m", "side")
    git(repo, "checkout", "--quiet", "main")
    git(repo, "merge", "--no-ff", "--no-edit", "side")
    merged_head = git(repo, "rev-parse", "HEAD").strip()
    with pytest.raises(HelperError) as exc:
        repo_git.compact_history(merged_head)
    assert exc.value.code == "MERGE_HISTORY"


def test_compact_rejects_other_refs_and_non_ancestor_target(tmp_path: Path) -> None:
    repo, shas, _trees = _repo_with_history(tmp_path, count=4)
    repo_git = GitRepo(repo)

    git(repo, "branch", "other", shas[1])
    with pytest.raises(HelperError) as exc:
        repo_git.compact_history(shas[3])
    assert exc.value.code == "UNSUPPORTED_REFS"
    assert git(repo, "rev-parse", "HEAD").strip() == shas[3]

    git(repo, "branch", "-D", "other")
    git(repo, "checkout", "--quiet", "--orphan", "detached-line")
    (repo / "orphan.conf").write_text("orphan\n")
    git(repo, "add", "--all")
    git(repo, "commit", "-m", "orphan")
    orphan = git(repo, "rev-parse", "HEAD").strip()
    git(repo, "checkout", "--quiet", "main")
    with pytest.raises(HelperError) as exc:
        repo_git.compact_history(orphan)
    assert exc.value.code == "INVALID_TARGET"


def test_compaction_recovery_conflict_preserves_branch_and_tags(tmp_path: Path) -> None:
    repo, shas, _ = _repo_with_history(tmp_path)
    git(repo, "tag", "release", shas[0])
    recovery = f"refs/etckeeper-manager/compaction/{shas[-1]}"
    git(repo, "update-ref", f"{recovery}/tags/release", shas[1])
    before = git(repo, "show-ref")
    with pytest.raises(HelperError) as exc:
        GitRepo(repo).compact_history(shas[3])
    assert exc.value.code == "GIT_FAILED"
    assert git(repo, "show-ref") == before


@pytest.mark.parametrize("kind", ["shallow", "replace"])
def test_compaction_requires_unmodified_full_history(tmp_path: Path, kind: str) -> None:
    repo, shas, _ = _repo_with_history(tmp_path)
    if kind == "shallow":
        (repo / ".git/shallow").write_text(shas[1] + "\n")
    else:
        git(repo, "replace", shas[1], shas[0])
    before = git(repo, "show-ref")
    with pytest.raises(HelperError) as exc:
        GitRepo(repo).compact_history(shas[3])
    assert exc.value.code == "UNSUPPORTED_HISTORY"
    assert git(repo, "show-ref") == before
