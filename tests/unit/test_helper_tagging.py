from datetime import datetime
from pathlib import Path

from etckeeper_manager.helper.git import GitRepo
from etckeeper_manager.helper.tagging import (
    AptTagger,
    apt_tag_enabled,
    set_apt_tag_enabled,
)
from tests.support import git, init_repo


def test_toggle_and_tag_only_on_new_commit(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "etc")
    (repo / "a").write_text("1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "one")
    g = GitRepo(repo)
    state = tmp_path / "state"
    run = tmp_path / "run"
    assert apt_tag_enabled(state) is True
    set_apt_tag_enabled(state, False)
    assert apt_tag_enabled(state) is False
    set_apt_tag_enabled(state, True)
    assert apt_tag_enabled(state) is True

    def now() -> datetime:
        return datetime(2026, 12, 16, 2, 15, 0)

    tagger = AptTagger(g, state, run, now=now)
    assert tagger.record_head() == g.head_sha()
    assert tagger.tag_after_run() is None
    tagger.record_head()
    (repo / "a").write_text("2\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "two")
    assert tagger.tag_after_run() == "apt-20261216-021500"
    assert g.head_commit().tags == ("apt-20261216-021500",)
    assert not tagger.head_file().exists()
    tagger.record_head()
    git(repo, "commit", "--allow-empty", "-m", "empty")
    assert tagger.tag_after_run() == "apt-20261216-021500-2"
