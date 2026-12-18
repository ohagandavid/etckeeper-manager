import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _deploy_module():
    spec = importlib.util.spec_from_file_location(
        "deploy_script", ROOT / "scripts" / "deploy.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_deploy_creates_config_unit_and_starts_user_service(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    module = _deploy_module()
    home = tmp_path / "home"
    repo = tmp_path / "checkout"
    home.mkdir()
    repo.mkdir()
    (repo / "packaging/systemd").mkdir(parents=True)
    (repo / "packaging/systemd/etckeeper-manager.service").write_text(
        "WorkingDirectory=@APP_DIR@\nEnvironment=ETCKEEPER_MANAGER_CONFIG=@CONFIG_PATH@\nExecStart=@APP_DIR@/.venv/bin/etckeeper-manager\n"
    )
    monkeypatch.setattr(module, "PROJECT_ROOT", repo)
    monkeypatch.setattr(
        module, "TEMPLATE_PATH", repo / "packaging/systemd/etckeeper-manager.service"
    )
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(module.os, "geteuid", lambda: 1000)
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    import install

    prompts: list[str] = []
    monkeypatch.setattr(
        install,
        "_prompt_credentials",
        lambda default="admin": (
            prompts.append(default) or "operator",
            "password-long-enough",
        ),
    )
    monkeypatch.setattr(install, "hash_password", lambda password: "hash-value")
    commands: list[tuple[list[str], Path | None]] = []
    monkeypatch.setattr(
        module, "_run", lambda argv, *, cwd=None: commands.append((list(argv), cwd))
    )

    assert module.main([]) == 0
    config = home / ".config/etckeeper-manager/config.toml"
    assert prompts == ["admin"]
    assert 'username = "operator"' in config.read_text()
    assert 'password_hash = "hash-value"' in config.read_text()
    assert config.stat().st_mode & 0o777 == 0o600
    unit = home / ".config/systemd/user/etckeeper-manager.service"
    assert unit.stat().st_mode & 0o777 == 0o644
    unit_text = unit.read_text()
    assert f"WorkingDirectory={repo.resolve()}" in unit_text
    assert f"ETCKEEPER_MANAGER_CONFIG={config.resolve()}" in unit_text
    assert "@APP_DIR@" not in unit_text and "@CONFIG_PATH@" not in unit_text
    assert commands[0] == (
        ["uv", "sync", "--frozen", "--no-dev", "--python", "3.12"],
        repo,
    )
    assert [command for command, _ in commands[1:]] == [
        ["systemctl", "--user", "daemon-reload"],
        ["systemctl", "--user", "enable", "etckeeper-manager.service"],
        ["systemctl", "--user", "restart", "etckeeper-manager.service"],
    ]
    assert all("sudo" not in " ".join(command) for command, _ in commands)
    assert "deployed" in capsys.readouterr().out.lower()


def test_deploy_does_not_rewrite_existing_config(tmp_path: Path, monkeypatch) -> None:
    module = _deploy_module()
    home, repo = tmp_path / "home", tmp_path / "repo"
    home.mkdir()
    (repo / "packaging/systemd").mkdir(parents=True)
    template = repo / "packaging/systemd/etckeeper-manager.service"
    template.write_text(
        "WorkingDirectory=@APP_DIR@\nEnvironment=ETCKEEPER_MANAGER_CONFIG=@CONFIG_PATH@\n"
    )
    config = home / ".config/etckeeper-manager/config.toml"
    config.parent.mkdir(parents=True)
    config.write_text("existing")
    monkeypatch.setattr(module, "PROJECT_ROOT", repo)
    monkeypatch.setattr(module, "TEMPLATE_PATH", template)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(module.os, "geteuid", lambda: 1000)
    commands: list[list[str]] = []
    monkeypatch.setattr(
        module, "_run", lambda argv, *, cwd=None: commands.append(list(argv))
    )
    assert module.main([]) == 0
    assert config.read_text() == "existing"
    assert len(commands) == 4
    assert not any("sudo" in " ".join(command) for command in commands)


def test_deploy_expands_tilde_config_and_rejects_unsafe_paths(
    tmp_path: Path, monkeypatch
) -> None:
    module = _deploy_module()
    home = tmp_path / "home"
    repo = tmp_path / "repo"
    home.mkdir()
    (repo / "packaging/systemd").mkdir(parents=True)
    template = repo / "packaging/systemd/etckeeper-manager.service"
    template.write_text("WorkingDirectory=@APP_DIR@\n")
    config = home / "custom/config.toml"
    config.parent.mkdir(parents=True)
    config.write_text("existing")
    monkeypatch.setattr(module, "PROJECT_ROOT", repo)
    monkeypatch.setattr(module, "TEMPLATE_PATH", template)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(module.os, "geteuid", lambda: 1000)
    commands: list[list[str]] = []
    monkeypatch.setattr(
        module, "_run", lambda argv, *, cwd=None: commands.append(list(argv))
    )
    assert module.main(["--config", "~/custom/config.toml"]) == 0
    unit = home / ".config/systemd/user/etckeeper-manager.service"
    assert f"WorkingDirectory={repo.resolve()}" in unit.read_text()
    assert not (Path.cwd() / "~").exists()
    with pytest.raises(ValueError):
        module._unit_path(Path("/tmp/bad%path"))


def test_deploy_unsafe_config_path_fails_before_side_effects(
    tmp_path: Path, monkeypatch
) -> None:
    module = _deploy_module()
    home = tmp_path / "home"
    repo = tmp_path / "repo"
    home.mkdir()
    (repo / "packaging/systemd").mkdir(parents=True)
    monkeypatch.setattr(module, "PROJECT_ROOT", repo)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(module.os, "geteuid", lambda: 1000)
    commands: list[list[str]] = []
    monkeypatch.setattr(
        module, "_run", lambda argv, *, cwd=None: commands.append(list(argv))
    )
    bad_config = home / "bad%path/config.toml"
    assert module.main(["--config", str(bad_config)]) == 1
    assert commands == []
    assert not bad_config.parent.exists()
