import subprocess
from pathlib import Path

import pytest

from etckeeper_manager.helper import etckeeper as etckeeper_module
from etckeeper_manager.helper.errors import HelperError
from etckeeper_manager.helper.etckeeper import MAX_COMMIT_MESSAGE, EtckeeperRunner
from tests.support import git, init_repo, make_stub_etckeeper

EXPECTED_SANITIZED_KEYS = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_NAMESPACE",
    "GIT_CEILING_DIRECTORIES",
)


@pytest.mark.parametrize(
    "message",
    ["", "   \n", "bad\x00message", "x" * (MAX_COMMIT_MESSAGE + 1)],
)
def test_commit_rejects_invalid_messages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, message: str
) -> None:
    def unexpected_run(*args: object, **kwargs: object) -> object:
        raise AssertionError("subprocess must not be called for invalid messages")

    monkeypatch.setattr(etckeeper_module.subprocess, "run", unexpected_run)
    runner = EtckeeperRunner(tmp_path)
    with pytest.raises(HelperError) as exc:
        runner.commit(message)
    assert exc.value.code == "INVALID_MESSAGE"
    assert str(MAX_COMMIT_MESSAGE) in exc.value.message


def test_commit_uses_sanitized_environment_and_returns_head(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, object] = {}

    def fake_run(
        command: list[str], **kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        captured["command"] = command
        captured.update(kwargs)
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    class FakeGitRepo:
        def __init__(self, root: Path) -> None:
            captured["root"] = root

        def head_sha(self) -> str:
            return "abc123"

    for key in EXPECTED_SANITIZED_KEYS:
        monkeypatch.setenv(key, "/unexpected")
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Untrusted Author")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "untrusted@example.com")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Untrusted Committer")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "untrusted-committer@example.com")
    monkeypatch.setattr(etckeeper_module.subprocess, "run", fake_run)
    monkeypatch.setattr(etckeeper_module, "GitRepo", FakeGitRepo)

    runner = EtckeeperRunner(tmp_path, bin="/opt/etckeeper", hostname="host1")
    assert runner.commit("change config") == "abc123"

    assert captured["command"] == [
        "/opt/etckeeper",
        "commit",
        "-d",
        str(tmp_path.resolve()),
        "--stdin",
    ]
    assert captured["input"] == "change config"
    assert captured["root"] == tmp_path
    assert captured["cwd"] == tmp_path
    assert captured["check"] is False
    assert captured["capture_output"] is True
    assert captured["text"] is True
    env = captured["env"]
    assert isinstance(env, dict)
    for key in EXPECTED_SANITIZED_KEYS:
        assert key not in env
    assert env["LC_ALL"] == "C"
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert env["GIT_AUTHOR_NAME"] == "etckeeper-manager"
    assert env["GIT_AUTHOR_EMAIL"] == "etckeeper-manager@host1"
    assert env["GIT_COMMITTER_NAME"] == "etckeeper-manager"
    assert env["GIT_COMMITTER_EMAIL"] == "etckeeper-manager@host1"


def test_commit_accepts_maximum_length_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FakeGitRepo:
        def __init__(self, root: Path) -> None:
            self.root = root

        def head_sha(self) -> str:
            return "head"

    monkeypatch.setattr(
        etckeeper_module.subprocess,
        "run",
        lambda *a, **k: subprocess.CompletedProcess(["etckeeper"], 0, "", ""),
    )
    monkeypatch.setattr(etckeeper_module, "GitRepo", FakeGitRepo)
    message = "x" * MAX_COMMIT_MESSAGE
    assert EtckeeperRunner(tmp_path).commit(message) == "head"


def test_hostname_defaults_and_empty_hostname_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(etckeeper_module.socket, "gethostname", lambda: "node-a")
    assert EtckeeperRunner(tmp_path).hostname == "node-a"
    monkeypatch.setattr(etckeeper_module.socket, "gethostname", lambda: "")
    assert EtckeeperRunner(tmp_path).hostname == "localhost"


def test_commit_maps_missing_executable_and_os_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = EtckeeperRunner(tmp_path)

    def missing(*args: object, **kwargs: object) -> object:
        raise FileNotFoundError("missing")

    monkeypatch.setattr(etckeeper_module.subprocess, "run", missing)
    with pytest.raises(HelperError) as exc:
        runner.commit("msg")
    assert exc.value.code == "COMMIT_FAILED"
    assert exc.value.message == "etckeeper executable not found"

    def os_error(*args: object, **kwargs: object) -> object:
        raise OSError("permission denied")

    monkeypatch.setattr(etckeeper_module.subprocess, "run", os_error)
    with pytest.raises(HelperError) as exc:
        runner.commit("msg")
    assert exc.value.code == "COMMIT_FAILED"
    assert exc.value.message == "Failed to run etckeeper: permission denied"


def test_commit_reports_subprocess_failure_detail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = EtckeeperRunner(tmp_path)

    monkeypatch.setattr(
        etckeeper_module.subprocess,
        "run",
        lambda *a, **k: subprocess.CompletedProcess(
            ["etckeeper"], 1, stdout="", stderr="  hook failed  \n"
        ),
    )
    with pytest.raises(HelperError) as exc:
        runner.commit("msg")
    assert exc.value.code == "COMMIT_FAILED"
    assert exc.value.message == "hook failed"
    assert exc.value.details == {"returncode": 1}

    monkeypatch.setattr(
        etckeeper_module.subprocess,
        "run",
        lambda *a, **k: subprocess.CompletedProcess(["etckeeper"], 7, "", "  "),
    )
    with pytest.raises(HelperError) as exc:
        runner.commit("msg")
    assert exc.value.message == "etckeeper commit failed (7)"
    assert exc.value.details == {"returncode": 7}

    monkeypatch.setattr(
        etckeeper_module.subprocess,
        "run",
        lambda *a, **k: subprocess.CompletedProcess(
            ["etckeeper"], 2, stdout="stdout detail\n", stderr=""
        ),
    )
    with pytest.raises(HelperError) as exc:
        runner.commit("msg")
    assert exc.value.code == "COMMIT_FAILED"
    assert exc.value.message == "stdout detail"
    assert exc.value.details == {"returncode": 2}


def test_commit_wraps_head_lookup_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FailingGitRepo:
        def __init__(self, root: Path) -> None:
            self.root = root

        def head_sha(self) -> str:
            raise HelperError("GIT_FAILED", "boom")

    monkeypatch.setattr(
        etckeeper_module.subprocess,
        "run",
        lambda *a, **k: subprocess.CompletedProcess(["etckeeper"], 0, "", ""),
    )
    monkeypatch.setattr(etckeeper_module, "GitRepo", FailingGitRepo)
    with pytest.raises(HelperError) as exc:
        EtckeeperRunner(tmp_path).commit("msg")
    assert exc.value.code == "COMMIT_FAILED"
    assert exc.value.message == "Commit succeeded but HEAD could not be read: boom"


def test_commit_end_to_end_with_stub_etckeeper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    empty_config = tmp_path / "empty-gitconfig"
    empty_config.write_text("")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty_config))
    repo = init_repo(tmp_path / "etc")
    (repo / "a.conf").write_text("one\n")
    git(repo, "add", "--all")
    git(repo, "commit", "-m", "base")
    (repo / "a.conf").write_text("two\n")
    stub = make_stub_etckeeper(tmp_path / "etckeeper")
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Untrusted Author")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "untrusted@example.com")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Untrusted Committer")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "untrusted-committer@example.com")

    runner = EtckeeperRunner(repo, bin=str(stub), hostname="host.example")
    sha = runner.commit("update a")

    assert sha == git(repo, "rev-parse", "HEAD").strip()
    assert git(repo, "log", "-1", "--format=%an <%ae>|%cn <%ce>").strip() == (
        "etckeeper-manager <etckeeper-manager@host.example>|"
        "etckeeper-manager <etckeeper-manager@host.example>"
    )
    assert git(repo, "status", "--porcelain") == ""
