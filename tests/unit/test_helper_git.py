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
