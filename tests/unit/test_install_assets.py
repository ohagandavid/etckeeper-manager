import ast
import importlib.util
import os
import re
import sys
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


def test_install_config_rendering_and_password_hash() -> None:
    module = _install_module()
    encoded = module.hash_password("a-long-password")
    assert verify_password("a-long-password", encoded)
    toml = module.render_config_toml(
        username="admin", password_hash=encoded, session_secret="s" * 32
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
    assert os.access(ROOT / "packaging/hooks/pre-commit.d/05rollback-guard", os.X_OK)

    helper = (ROOT / "packaging/systemd/etckeeper-manager-helper.service").read_text()
    assert "User=root" in helper and "Group=root" in helper
    assert "EnvironmentFile=/etc/etckeeper-manager/helper.env" in helper
    assert "--serve --socket /run/etckeeper-manager/helper.sock" in helper
    assert "--allowed-uid ${ETCKEEPER_MANAGER_ALLOWED_UID}" in helper
    app_unit = (ROOT / "packaging/systemd/etckeeper-manager.service").read_text()
    assert "WorkingDirectory=@APP_DIR@" in app_unit
    assert "Environment=ETCKEEPER_MANAGER_CONFIG=@CONFIG_PATH@" in app_unit
    assert "ExecStart=@APP_DIR@/.venv/bin/etckeeper-manager" in app_unit
    assert "WantedBy=default.target" in app_unit
    assert (
        "User=" not in app_unit
        and "Group=" not in app_unit
        and "multi-user.target" not in app_unit
    )
    timer = (ROOT / "packaging/systemd/etckeeper-manager-rollback.timer").read_text()
    assert "OnBootSec=2s" in timer and "OnUnitActiveSec=15s" in timer

    installer = (ROOT / "scripts/install.py").read_text()
    assert not re.search(r"chmod[^\n]*/etc/\.git", installer)
    assert not re.search(r"chown[^\n]*/etc\.(git|etckeeper)", installer)
    assert "/opt/etckeeper-manager" not in installer
    assert "def _install_app" not in installer and "sudoers_line" not in installer
    assert "_install_sudoers" not in installer and "SUDOERS_PATH" not in installer
    assert "NOPASSWD:" not in installer
    assert "SUDOERS_DROPIN.unlink" in installer


def test_installed_helper_only_imports_helper_package() -> None:
    helper_dir = ROOT / "src" / "etckeeper_manager" / "helper"
    for path in sorted(helper_dir.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module is not None:
                if node.module.startswith("etckeeper_manager"):
                    assert node.module.startswith("etckeeper_manager.helper"), (
                        f"{path.name} imports non-helper module {node.module}"
                    )
                else:
                    root_module = node.module.split(".")[0]
                    assert root_module in sys.stdlib_module_names, (
                        f"{path.name} imports non-stdlib module {node.module}"
                    )
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("etckeeper_manager"):
                        assert alias.name.startswith("etckeeper_manager.helper"), (
                            f"{path.name} imports non-helper module {alias.name}"
                        )
                    else:
                        root_module = alias.name.split(".")[0]
                        assert root_module in sys.stdlib_module_names, (
                            f"{path.name} imports non-stdlib module {alias.name}"
                        )


def test_create_config_rejects_symlinked_parent(tmp_path: Path) -> None:
    module = _install_module()
    home = tmp_path / "home"
    home.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    sentinel = outside / "sentinel"
    sentinel.write_text("keep")
    (home / ".config").symlink_to(outside, target_is_directory=True)
    config = home / ".config/etckeeper-manager/config.toml"
    try:
        module.create_config(config, owner=(os.getuid(), os.getgid()))
    except RuntimeError as exc:
        assert "unsafe" in str(exc) or "not owned" in str(exc)
    else:
        raise AssertionError("symlinked config parent was accepted")
    assert sentinel.read_text() == "keep"
    assert not (outside / "etckeeper-manager").exists()


def test_create_config_migrates_and_removes_legacy(tmp_path: Path) -> None:
    module = _install_module()
    home = tmp_path / "home"
    home.mkdir()
    legacy = tmp_path / "legacy.toml"
    legacy.write_text(
        '[admin]\nusername = "migrated"\npassword_hash = "hash"\n'
        '[app]\nhost = "127.0.0.1"\nport = 9000\n'
    )
    config = home / ".config/etckeeper-manager/config.toml"
    assert module.create_config(config, legacy, owner=(os.getuid(), os.getgid())) == (
        "127.0.0.1",
        9000,
    )
    assert config.stat().st_mode & 0o777 == 0o600
    assert 'username = "migrated"' in config.read_text()
    assert not legacy.exists()


def test_create_config_normalizes_existing_config_mode(tmp_path: Path) -> None:
    module = _install_module()
    home = tmp_path / "home"
    config = home / ".config/etckeeper-manager/config.toml"
    config.parent.mkdir(parents=True)
    config.write_text('[admin]\nusername = "existing"\npassword_hash = "hash"\n')
    config.chmod(0o644)
    assert module.create_config(config, owner=(os.getuid(), os.getgid())) == (
        "0.0.0.0",
        8080,
    )
    assert config.stat().st_mode & 0o777 == 0o600
    assert 'username = "existing"' in config.read_text()


def test_create_config_rejects_symlinked_config_file(tmp_path: Path) -> None:
    module = _install_module()
    home = tmp_path / "home"
    config = home / ".config/etckeeper-manager/config.toml"
    config.parent.mkdir(parents=True)
    outside = tmp_path / "outside.toml"
    outside.write_text("keep")
    config.symlink_to(outside)
    try:
        module.create_config(config, owner=(os.getuid(), os.getgid()))
    except RuntimeError as exc:
        assert "unsafe" in str(exc) or "not a regular file" in str(exc)
    else:
        raise AssertionError("symlinked config file was accepted")
    assert outside.read_text() == "keep"
    assert config.is_symlink()
