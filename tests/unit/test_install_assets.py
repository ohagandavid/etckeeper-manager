import importlib.util
import os
import re
from pathlib import Path

from etckeeper_manager.core.auth import verify_password

ROOT = Path(__file__).resolve().parents[2]


def _install_module():
    spec = importlib.util.spec_from_file_location(
        "install_script", ROOT / "scripts" / "install.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_install_chrome_and_config() -> None:
    module = _install_module()
    encoded = module.hash_password("a-long-password")
    assert verify_password("a-long-password", encoded)
    assert (
        module.sudoers_line() == "etckeeper-manager ALL=(root) NOPASSWD: "
        '/usr/local/libexec/etckeeper-manager-helper ""\n'
    )
    toml = module.render_config_toml(
        username="admin",
        password_hash=encoded,
        session_secret="s" * 32,
    )
    assert "[admin]" in toml and 'username = "admin"' in toml and "[app]" in toml


def test_hook_and_systemd_assets() -> None:
    assert (
        "--guard-commit"
        in (ROOT / "packaging/hooks/pre-commit.d/05rollback-guard").read_text()
    )
    guard_apt = (ROOT / "packaging/hooks/pre-install.d/05rollback-guard").read_text()
    assert "--guard-apt" in guard_apt and "|| true" not in guard_apt
    record = ROOT / "packaging/hooks/pre-install.d/90manager-record-head"
    tag = ROOT / "packaging/hooks/post-install.d/90manager-tag-apt"
    assert "--record-apt-head" in record.read_text() and os.access(record, os.X_OK)
    assert "--tag-apt" in tag.read_text() and os.access(tag, os.X_OK)
    assert os.access(
        ROOT / "packaging/hooks/pre-commit.d/05rollback-guard",
        os.X_OK,
    )
    app_unit = (ROOT / "packaging/systemd/etckeeper-manager.service").read_text()
    assert (
        "User=etckeeper-manager" in app_unit and "NoNewPrivileges=true" not in app_unit
    )
    timer = (ROOT / "packaging/systemd/etckeeper-manager-rollback.timer").read_text()
    assert "OnBootSec=2s" in timer and "OnUnitActiveSec=15s" in timer
    installer = (ROOT / "scripts" / "install.py").read_text()
    assert not re.search(r"chmod[^\n]*/etc/\.git", installer)
    assert not re.search(r"chown[^\n]*/etc/\.(git|etckeeper)", installer)


def test_install_app_uses_service_accessible_python(
    tmp_path: Path, monkeypatch
) -> None:
    module = _install_module()
    app_dir = tmp_path / "opt" / "etckeeper-manager"
    stale = app_dir / ".venv" / "bin" / "stale-python"
    stale.parent.mkdir(parents=True)
    stale.write_text("old")
    captured: dict[str, object] = {}

    def fake_run(argv, env=None):
        if env is None:
            raise AssertionError(
                "_install_app must pass an env with UV_PYTHON_INSTALL_DIR"
            )
        captured["argv"] = list(argv)
        captured["env"] = env
        python_dir = Path(env["UV_PYTHON_INSTALL_DIR"])
        python = python_dir / "cpython-3.12-test" / "bin" / "python3.12"
        python.parent.mkdir(parents=True, exist_ok=True)
        python.write_text("")
        bin_dir = app_dir / ".venv" / "bin"
        bin_dir.mkdir(parents=True, exist_ok=True)
        link = bin_dir / "python"
        if link.exists() or link.is_symlink():
            link.unlink()
        link.symlink_to(python)

    monkeypatch.setattr(module, "APP_DIR", app_dir)
    monkeypatch.setattr(module, "PROJECT_ROOT", ROOT)
    monkeypatch.setattr(module.os, "chown", lambda *args, **kwargs: None)
    monkeypatch.setattr(module, "_copy_tree", lambda src, dst: None)
    monkeypatch.setattr(module, "_copy_file", lambda src, dst, mode=0o644: None)
    monkeypatch.setattr(
        module,
        "_ensure_accessible_root_tree",
        lambda root: None,
        raising=False,
    )
    monkeypatch.setattr(module, "_find_uv", lambda: "/fake/uv")
    monkeypatch.setattr(module, "_run", fake_run)

    module._install_app()

    assert not stale.exists()
    argv = captured["argv"]
    assert isinstance(argv, list)
    assert "--python" in argv and "3.12" in argv
    env = captured["env"]
    assert isinstance(env, dict)
    assert env["UV_PYTHON_PREFERENCE"] == "only-managed"
    assert Path(env["UV_PYTHON_INSTALL_DIR"]) == app_dir / ".python"
