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
