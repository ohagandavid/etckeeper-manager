import pytest

from etckeeper_manager.helper.errors import HelperError
from etckeeper_manager.helper.paths import validate_ref, validate_rel_path


@pytest.mark.parametrize("path", ["ssh/sshd_config", "a b/c", ".hidden", "x\ny"])
def test_valid_paths(path: str) -> None:
    assert validate_rel_path(path) == path


@pytest.mark.parametrize(
    "path",
    [
        "",
        "/etc/passwd",
        "../x",
        "a/../b",
        ".git/config",
        "a/.git",
        "x\x00y",
        "x\ry",
    ],
)
def test_invalid_paths(path: str) -> None:
    with pytest.raises(HelperError):
        validate_rel_path(path)


@pytest.mark.parametrize("ref", ["HEAD", "HEAD~1", "HEAD^2", "main", "v1.2", "a" * 40])
def test_valid_refs(ref: str) -> None:
    assert validate_ref(ref) == ref


@pytest.mark.parametrize(
    "ref", ["", "-x", "--output=/tmp/x", "a..b", "a@{1}", "a.lock", "a/b c"]
)
def test_invalid_refs(ref: str) -> None:
    with pytest.raises(HelperError):
        validate_ref(ref)
