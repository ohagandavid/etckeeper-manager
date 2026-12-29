import pytest

from etckeeper_manager.helper.config import (
    parse_etckeeper_config,
    update_etckeeper_config,
)
from etckeeper_manager.helper.errors import HelperError

SAMPLE = """# keep this comment
VCS="git"
#AVOID_DAILY_AUTOCOMMITS=1
HIGHLEVEL_PACKAGE_MANAGER=apt
LOWLEVEL_PACKAGE_MANAGER=dpkg
PUSH_REMOTE=""
GIT_COMMIT_OPTIONS=""
"""


def test_parse_effective_values() -> None:
    values = parse_etckeeper_config(SAMPLE)
    assert values["VCS"] == "git"
    assert values["AVOID_DAILY_AUTOCOMMITS"] is False
    assert values["HIGHLEVEL_PACKAGE_MANAGER"] == "apt"


def test_update_preserves_comments_and_sets_toggle() -> None:
    out = update_etckeeper_config(
        SAMPLE, {"AVOID_DAILY_AUTOCOMMITS": True, "PUSH_REMOTE": "origin backup"}
    )
    assert "# keep this comment" in out
    assert "\nAVOID_DAILY_AUTOCOMMITS=1\n" in out
    assert 'PUSH_REMOTE="origin backup"' in out


@pytest.mark.parametrize("bad", ["x; rm -rf /", "$(id)", "`id`", 'a"b', "a\nb"])
def test_injection_rejected(bad: str) -> None:
    with pytest.raises(HelperError):
        update_etckeeper_config(SAMPLE, {"GIT_COMMIT_OPTIONS": bad})


def test_bad_key_and_vcs_change_rejected() -> None:
    with pytest.raises(HelperError):
        update_etckeeper_config(SAMPLE, {"VCS": "hg"})
    with pytest.raises(HelperError):
        update_etckeeper_config(SAMPLE, {"UNKNOWN": "x"})


@pytest.mark.parametrize(
    "option", ["--amend", "--no-verify", "-n", "--dry-run", "a.conf"]
)
def test_unsafe_commit_options_rejected(option: str) -> None:
    with pytest.raises(HelperError):
        update_etckeeper_config(SAMPLE, {"GIT_COMMIT_OPTIONS": option})
