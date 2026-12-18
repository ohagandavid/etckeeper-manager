import json
from io import StringIO
from pathlib import Path

from etckeeper_manager.helper.cli import main
from etckeeper_manager.helper.service import HelperPaths
from tests.support import git, init_repo, make_stub_etckeeper


def _paths(tmp_path: Path) -> HelperPaths:
    repo = init_repo(tmp_path / "etc")
    (repo / "a").write_text("1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "one")
    stub = make_stub_etckeeper(tmp_path / "etckeeper")
    return HelperPaths(
        etc_dir=repo,
        state_dir=tmp_path / "state",
        run_dir=tmp_path / "run",
        etckeeper_bin=str(stub),
    )


def test_cli_json_and_guard(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    out, err = StringIO(), StringIO()
    rc = main(
        [],
        paths=paths,
        stdin=StringIO(json.dumps({"op": "status", "params": {}})),
        stdout=out,
        stderr=err,
    )
    assert rc == 0 and json.loads(out.getvalue())["ok"] is True
    out = StringIO()
    main(
        [],
        paths=paths,
        stdin=StringIO(json.dumps({"op": "nope", "params": {}})),
        stdout=out,
        stderr=err,
    )
    assert json.loads(out.getvalue())["error"]["code"] == "UNKNOWN_OP"
    assert (
        main(
            ["--guard-commit"],
            paths=paths,
            stdin=StringIO(),
            stdout=StringIO(),
            stderr=StringIO(),
        )
        == 0
    )


def test_cli_serve_requires_allowed_uid(monkeypatch) -> None:
    monkeypatch.delenv("ETCKEEPER_MANAGER_ALLOWED_UID", raising=False)
    err = StringIO()
    assert main(["--serve"], stderr=err) == 2
    assert "--allowed-uid UID" in err.getvalue()


def test_cli_serve_accepts_environment_uid(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("ETCKEEPER_MANAGER_ALLOWED_UID", "not-a-uid")
    err = StringIO()
    assert main(["--serve", "--socket", str(tmp_path / "sock")], stderr=err) == 2


def test_cli_apt_hooks_tag_new_commit(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    assert (
        main(
            ["--record-apt-head"],
            paths=paths,
            stdin=StringIO(),
            stdout=StringIO(),
            stderr=StringIO(),
        )
        == 0
    )
    repo = paths.etc_dir
    (repo / "a").write_text("2\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "two")
    assert (
        main(
            ["--tag-apt"],
            paths=paths,
            stdin=StringIO(),
            stdout=StringIO(),
            stderr=StringIO(),
        )
        == 0
    )
    tags = git(repo, "tag", "--list", "apt-*").strip().splitlines()
    assert len(tags) == 1 and tags[0].startswith("apt-")
