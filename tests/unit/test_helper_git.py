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
    git(repo, "add", "--all")
    git(repo, "commit", "-m", "one")
    g = GitRepo(repo)
    g.ensure_clean()
    (repo / "a").write_text("two\n")
    (repo / "new").write_text("x\n")
    with pytest.raises(HelperError) as exc:
        g.ensure_clean()
    assert exc.value.code == "TREE_DIRTY"
    assert set(exc.value.details["paths"]) == {"a", "new"}


def test_ignored_paths_lists_ignored_files_recursively(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "etc")
    (repo / ".gitignore").write_text("*.log\nignored_dir/\n")
    (repo / "tracked.conf").write_text("x\n")
    git(repo, "add", "--all")
    git(repo, "commit", "-m", "base")
    (repo / "new.conf").write_text("new\n")
    (repo / "debug.log").write_text("log\n")
    ignored_dir = repo / "ignored_dir" / "nested"
    ignored_dir.mkdir(parents=True)
    (ignored_dir / "state.txt").write_text("ignored\n")

    ignored = GitRepo(repo).ignored_paths()
    assert set(ignored) == {"debug.log", "ignored_dir/nested/state.txt"}
    assert ignored == sorted(ignored)


def test_file_content_and_diff_limits(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "etc")
    (repo / "bin").write_bytes(b"\x00\x01")
    (repo / "link").symlink_to("bin")
    (repo / "text").write_text("old\n")
    git(repo, "add", "--all")
    git(repo, "commit", "-m", "base")
    ch = repo / "text"
    ch.write_text("new\n")
    git(repo, "add", "--all")
    git(repo, "commit", "-m", "change")
    g = GitRepo(repo)
    assert g.file_content("bin", "HEAD").kind == "binary"
    assert g.file_content("link", "HEAD").kind == "symlink"
    assert g.file_content("text", "HEAD").editable is True
    patch, truncated = g.diff("HEAD~1", "HEAD", "text")
    assert "-old" in patch and "+new" in patch and not truncated


def test_last_commits_handles_newline_paths_and_literal_pathspecs(
    tmp_path: Path,
) -> None:
    repo = init_repo(tmp_path / "etc")
    newline_path = "line\nbreak.conf"
    literal_glob = "star*.conf"
    (repo / newline_path).write_text("one\n")
    (repo / literal_glob).write_text("one\n")
    (repo / "star-one.conf").write_text("one\n")
    git(repo, "add", "--all")
    git(repo, "commit", "-m", "one")
    first = git(repo, "rev-parse", "HEAD").strip()

    (repo / newline_path).unlink()
    (repo / "star-one.conf").write_text("two\n")
    git(repo, "add", "--all")
    git(repo, "commit", "-m", "two")
    second = git(repo, "rev-parse", "HEAD").strip()

    latest = GitRepo(repo).last_commits([newline_path, literal_glob])
    assert latest[newline_path].sha == second
    assert latest[literal_glob].sha == first
    assert latest[newline_path].rank == 0
    assert latest[literal_glob].rank == 1


def test_last_commit_rank_uses_full_history_not_filtered_subset(
    tmp_path: Path,
) -> None:
    repo = init_repo(tmp_path / "etc")
    (repo / "target.conf").write_text("one\n")
    git(repo, "add", "--all")
    git(repo, "commit", "-m", "one")
    target_commit = git(repo, "rev-parse", "HEAD").strip()
    (repo / "unrelated.conf").write_text("two\n")
    git(repo, "add", "--all")
    git(repo, "commit", "-m", "two")
    (repo / "unrelated.conf").write_text("three\n")
    git(repo, "add", "--all")
    git(repo, "commit", "-m", "three")

    latest = GitRepo(repo).last_commits(["target.conf"])
    assert latest["target.conf"].sha == target_commit
    assert latest["target.conf"].rank == 2
