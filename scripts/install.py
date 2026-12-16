#!/usr/bin/env python3
"""One-time root installer for Etckeeper Manager (stdlib-only, Python 3.11+)."""

from __future__ import annotations

import argparse
import getpass
import grp
import hashlib
import json
import os
import pwd
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Sequence
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
APP_DIR = Path("/opt/etckeeper-manager")
HELPER_LIB_DIR = Path("/usr/local/lib/etckeeper-manager")
HELPER_PACKAGE_DIR = HELPER_LIB_DIR / "etckeeper_manager"
HELPER_BIN = Path("/usr/local/libexec/etckeeper-manager-helper")
MANAGER_CONFIG_DIR = Path("/etc/etckeeper-manager")
MANAGER_CONFIG_PATH = MANAGER_CONFIG_DIR / "config.toml"
SUDOERS_PATH = Path("/etc/sudoers.d/etckeeper-manager")
TMPFILES_PATH = Path("/etc/tmpfiles.d/etckeeper-manager.conf")
STATE_DIR = Path("/var/lib/etckeeper-manager")
RUN_DIR = Path("/run/etckeeper-manager")
SYSTEMD_DIR = Path("/etc/systemd/system")
ETCKEEPER_DIR = Path("/etc/etckeeper")
ETCKEEPER_CONF = ETCKEEPER_DIR / "etckeeper.conf"
APP_USER = "etckeeper-manager"

SCRYPT_N = 16384
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32
SALT_BYTES = 16

IGNORE_PATTERNS = shutil.ignore_patterns(
    "__pycache__", "*.pyc", ".mypy_cache", ".ruff_cache"
)


def hash_password(password: str) -> str:
    """Return an scrypt hash format-compatible with core.auth."""
    salt = secrets.token_bytes(SALT_BYTES)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
    )
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${digest.hex()}"


def _toml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def render_config_toml(
    *,
    username: str,
    password_hash: str,
    session_secret: str,
    host: str = "0.0.0.0",
    port: int = 8080,
    cookie_secure: bool = False,
    session_max_age_seconds: int = 43200,
) -> str:
    """Render the manager config TOML with safely escaped strings."""
    return (
        "# Etckeeper Manager configuration\n"
        "[admin]\n"
        f"username = {_toml_string(username)}\n"
        f"password_hash = {_toml_string(password_hash)}\n"
        "\n"
        "[app]\n"
        f"session_secret = {_toml_string(session_secret)}\n"
        f"host = {_toml_string(host)}\n"
        f"port = {port}\n"
        f"cookie_secure = {'true' if cookie_secure else 'false'}\n"
        f"session_max_age_seconds = {session_max_age_seconds}\n"
    )


def sudoers_line() -> str:
    """Return the exact sudoers drop-in allowing only the no-arg helper."""
    return (
        "etckeeper-manager ALL=(root) NOPASSWD: "
        '/usr/local/libexec/etckeeper-manager-helper ""\n'
    )


def _run(argv: Sequence[str], *, env: dict[str, str] | None = None) -> None:
    subprocess.run(list(argv), check=True, env=env)


def _find_uv() -> str:
    env_uv = os.environ.get("UV_BIN")
    if env_uv:
        return env_uv
    found = shutil.which("uv")
    if found:
        return found
    sudo_user = os.environ.get("SUDO_USER")
    if sudo_user:
        try:
            home = pwd.getpwnam(sudo_user).pw_dir
        except KeyError:
            home = ""
        if home:
            candidate = Path(home) / ".local" / "bin" / "uv"
            if candidate.exists():
                return str(candidate)
    raise RuntimeError("uv executable not found; set UV_BIN to its path")


def _write_text_root(
    path: Path, text: str, mode: int, uid: int = 0, gid: int = 0
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temp_path = Path(temp_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_path, mode)
        os.chown(temp_path, uid, gid)
        os.replace(temp_path, path)
    except Exception:
        try:
            temp_path.unlink()
        except FileNotFoundError:
            pass
        raise


def _own_root_tree(root: Path) -> None:
    for current, dirs, files in os.walk(root):
        os.chown(current, 0, 0)
        os.chmod(current, 0o755)
        for name in dirs:
            path = Path(current) / name
            os.chown(path, 0, 0)
            os.chmod(path, 0o755)
        for name in files:
            path = Path(current) / name
            os.chown(path, 0, 0)
            os.chmod(path, 0o644)


def _ensure_accessible_root_tree(root: Path) -> None:
    """Make a root-owned runtime tree readable/executable by service users."""
    for current, dirs, files in os.walk(root):
        current_path = Path(current)
        os.chown(current_path, 0, 0)
        os.chmod(current_path, 0o755)
        for name in dirs:
            path = current_path / name
            if path.is_symlink():
                os.chown(path, 0, 0, follow_symlinks=False)
                continue
            os.chown(path, 0, 0)
            os.chmod(path, 0o755)
        for name in files:
            path = current_path / name
            if path.is_symlink():
                os.chown(path, 0, 0, follow_symlinks=False)
                continue
            os.chown(path, 0, 0)
            file_mode = stat.S_IMODE(path.stat().st_mode)
            os.chmod(path, 0o755 if file_mode & 0o111 else 0o644)


def _copy_tree(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dst, dirs_exist_ok=True, ignore=IGNORE_PATTERNS)
    _own_root_tree(dst)


def _copy_file(src: Path, dst: Path, mode: int = 0o644) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    os.chown(dst, 0, 0)
    os.chmod(dst, mode)


def _check_prerequisites() -> None:
    if shutil.which("etckeeper") is None:
        raise RuntimeError("etckeeper executable not found")
    if shutil.which("git") is None:
        raise RuntimeError("git executable not found")
    if not Path("/etc/.git").is_dir():
        raise RuntimeError("/etc/.git is missing or not a directory")
    if not ETCKEEPER_CONF.is_file():
        raise RuntimeError(f"{ETCKEEPER_CONF} is missing; install etckeeper first")
    conf_text = ETCKEEPER_CONF.read_text(encoding="utf-8")
    if (
        re.search(
            r"^\s*VCS\s*=\s*['\"]?git['\"]?\s*$",
            conf_text,
            re.MULTILINE,
        )
        is None
    ):
        raise RuntimeError('etckeeper must be configured with VCS="git"')


def _ensure_app_user() -> tuple[int, int]:
    try:
        user = pwd.getpwnam(APP_USER)
    except KeyError:
        useradd = shutil.which("useradd") or "/usr/sbin/useradd"
        _run(
            [
                useradd,
                "--system",
                "--user-group",
                "--home-dir",
                str(STATE_DIR),
                "--no-create-home",
                "--shell",
                "/usr/sbin/nologin",
                APP_USER,
            ]
        )
        user = pwd.getpwnam(APP_USER)
    try:
        group = grp.getgrnam(APP_USER)
    except KeyError:
        groupadd = shutil.which("groupadd") or "/usr/sbin/groupadd"
        _run([groupadd, "--system", APP_USER])
        group = grp.getgrnam(APP_USER)
    return user.pw_uid, group.gr_gid


def _read_existing_config() -> dict[str, object]:
    if not MANAGER_CONFIG_PATH.exists():
        return {}
    try:
        data = tomllib.loads(MANAGER_CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _section(data: dict[str, object], name: str) -> dict[str, object]:
    value = data.get(name)
    return value if isinstance(value, dict) else {}


def _prompt_credentials(
    default_username: str = "admin",
) -> tuple[str, str]:
    entered = input(f"Admin username [{default_username}]: ").strip()
    username = entered or default_username
    while True:
        password = getpass.getpass("Admin password (minimum 12 chars): ")
        if len(password) < 12:
            print(
                "Password must be at least 12 characters.",
                file=sys.stderr,
            )
            continue
        confirm = getpass.getpass("Confirm password: ")
        if password != confirm:
            print("Passwords do not match.", file=sys.stderr)
            continue
        return username, password


def _install_app() -> None:
    APP_DIR.mkdir(parents=True, exist_ok=True)
    os.chown(APP_DIR, 0, 0)
    os.chmod(APP_DIR, 0o755)
    _copy_tree(
        PROJECT_ROOT / "src" / "etckeeper_manager",
        APP_DIR / "src" / "etckeeper_manager",
    )
    for name in ("pyproject.toml", "uv.lock", "README.md"):
        source = PROJECT_ROOT / name
        if source.exists():
            _copy_file(source, APP_DIR / name)
    venv_dir = APP_DIR / ".venv"
    if venv_dir.is_symlink() or venv_dir.is_file():
        venv_dir.unlink()
    elif venv_dir.exists():
        shutil.rmtree(venv_dir)
    python_dir = APP_DIR / ".python"
    python_dir.mkdir(parents=True, exist_ok=True)
    os.chown(python_dir, 0, 0)
    os.chmod(python_dir, 0o755)
    uv = _find_uv()
    env = os.environ.copy()
    env["UV_PYTHON_INSTALL_DIR"] = str(python_dir)
    env["UV_PYTHON_PREFERENCE"] = "only-managed"
    _run(
        [
            uv,
            "sync",
            "--frozen",
            "--no-dev",
            "--python",
            "3.12",
            "--project",
            str(APP_DIR),
        ],
        env=env,
    )
    _ensure_accessible_root_tree(APP_DIR)
    venv_python = APP_DIR / ".venv" / "bin" / "python"
    try:
        resolved_python = venv_python.resolve(strict=True)
    except OSError as exc:
        raise RuntimeError(
            f"installed app virtualenv has no usable Python at {venv_python}"
        ) from exc
    if not resolved_python.is_relative_to(python_dir.resolve()):
        raise RuntimeError(
            f"app virtualenv Python {resolved_python} is outside "
            f"service-accessible runtime directory {python_dir}"
        )


def _install_helper() -> None:
    HELPER_LIB_DIR.mkdir(parents=True, exist_ok=True)
    os.chown(HELPER_LIB_DIR, 0, 0)
    os.chmod(HELPER_LIB_DIR, 0o755)
    _copy_tree(
        PROJECT_ROOT / "src" / "etckeeper_manager" / "helper",
        HELPER_PACKAGE_DIR / "helper",
    )
    _write_text_root(
        HELPER_PACKAGE_DIR / "__init__.py",
        '"""Installed stdlib-only helper package."""\n',
        0o644,
    )
    _own_root_tree(HELPER_PACKAGE_DIR)
    HELPER_BIN.parent.mkdir(parents=True, exist_ok=True)
    os.chown(HELPER_BIN.parent, 0, 0)
    os.chmod(HELPER_BIN.parent, 0o755)
    wrapper = (
        "#!/bin/sh\n"
        "set -eu\n"
        "exec /usr/bin/python3 -I -c "
        "'import sys; "
        'sys.path.insert(0, "/usr/local/lib/etckeeper-manager"); '
        "from etckeeper_manager.helper.cli import main; "
        'raise SystemExit(main())\' "$@"\n'
    )
    _write_text_root(HELPER_BIN, wrapper, 0o755)


def _install_sudoers() -> None:
    SUDOERS_PATH.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temp_name = tempfile.mkstemp(
        prefix=".etckeeper-manager.", dir=SUDOERS_PATH.parent
    )
    temp_path = Path(temp_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(sudoers_line())
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_path, 0o440)
        os.chown(temp_path, 0, 0)
        visudo = shutil.which("visudo") or "/usr/sbin/visudo"
        _run([visudo, "-cf", str(temp_path)])
        os.replace(temp_path, SUDOERS_PATH)
    except Exception:
        try:
            temp_path.unlink()
        except FileNotFoundError:
            pass
        raise
    os.chown(SUDOERS_PATH, 0, 0)
    os.chmod(SUDOERS_PATH, 0o440)


def _install_hooks() -> None:
    hook_source = PROJECT_ROOT / "packaging" / "hooks"
    hooks = {
        "pre-commit.d/05rollback-guard": "pre-commit.d/05rollback-guard",
        "pre-install.d/05rollback-guard": "pre-install.d/05rollback-guard",
        "pre-install.d/90manager-record-head": ("pre-install.d/90manager-record-head"),
        "post-install.d/90manager-tag-apt": ("post-install.d/90manager-tag-apt"),
    }
    for relative, source_relative in hooks.items():
        _copy_file(
            hook_source / source_relative,
            ETCKEEPER_DIR / relative,
            0o755,
        )


def _install_systemd() -> None:
    SYSTEMD_DIR.mkdir(parents=True, exist_ok=True)
    for name in (
        "etckeeper-manager.service",
        "etckeeper-manager-rollback.service",
        "etckeeper-manager-rollback.timer",
    ):
        _copy_file(
            PROJECT_ROOT / "packaging" / "systemd" / name,
            SYSTEMD_DIR / name,
        )
    _write_text_root(
        TMPFILES_PATH,
        "d /run/etckeeper-manager 0700 root root -\n",
        0o644,
    )


def _configure_admin(reset_admin: bool, uid: int, gid: int) -> tuple[str, int]:
    existing = _read_existing_config()
    existing_admin = _section(existing, "admin")
    existing_app = _section(existing, "app")
    if not MANAGER_CONFIG_PATH.exists() or reset_admin:
        default_username = "admin"
        existing_username = existing_admin.get("username")
        if isinstance(existing_username, str) and existing_username:
            default_username = existing_username
        username, password = _prompt_credentials(default_username)
        encoded = hash_password(password)
        existing_secret = existing_app.get("session_secret")
        session_secret = (
            existing_secret
            if isinstance(existing_secret, str) and existing_secret
            else secrets.token_urlsafe(48)
        )
        existing_host = existing_app.get("host")
        host = (
            existing_host
            if isinstance(existing_host, str) and existing_host
            else "0.0.0.0"
        )
        existing_port = existing_app.get("port")
        port = (
            existing_port
            if isinstance(existing_port, int) and not isinstance(existing_port, bool)
            else 8080
        )
        existing_secure = existing_app.get("cookie_secure")
        cookie_secure = existing_secure if isinstance(existing_secure, bool) else False
        existing_age = existing_app.get("session_max_age_seconds")
        session_max_age = (
            existing_age
            if isinstance(existing_age, int) and not isinstance(existing_age, bool)
            else 43200
        )
        config_text = render_config_toml(
            username=username,
            password_hash=encoded,
            session_secret=session_secret,
            host=host,
            port=port,
            cookie_secure=cookie_secure,
            session_max_age_seconds=session_max_age,
        )
        _write_text_root(MANAGER_CONFIG_PATH, config_text, 0o640, 0, gid)
        return host, port
    os.chown(MANAGER_CONFIG_PATH, 0, gid)
    os.chmod(MANAGER_CONFIG_PATH, 0o640)
    existing_host = existing_app.get("host")
    host = (
        existing_host if isinstance(existing_host, str) and existing_host else "0.0.0.0"
    )
    existing_port = existing_app.get("port")
    port = (
        existing_port
        if isinstance(existing_port, int) and not isinstance(existing_port, bool)
        else 8080
    )
    return host, port


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Install Etckeeper Manager system files and services."
    )
    parser.add_argument(
        "--reset-admin",
        action="store_true",
        help="Prompt for a new admin username/password and rewrite config",
    )
    args = parser.parse_args(argv)
    if os.geteuid() != 0:
        print(
            "This installer must be run as root (use sudo).",
            file=sys.stderr,
        )
        return 1
    try:
        _check_prerequisites()
        _uid, gid = _ensure_app_user()
        MANAGER_CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        os.chown(MANAGER_CONFIG_DIR, 0, gid)
        os.chmod(MANAGER_CONFIG_DIR, 0o750)
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        os.chown(STATE_DIR, 0, 0)
        os.chmod(STATE_DIR, 0o700)
        RUN_DIR.mkdir(parents=True, exist_ok=True)
        os.chown(RUN_DIR, 0, 0)
        os.chmod(RUN_DIR, 0o700)
        host, port = _configure_admin(args.reset_admin, 0, gid)
        _install_app()
        _install_helper()
        _install_sudoers()
        _install_hooks()
        _install_systemd()
        systemctl = shutil.which("systemctl") or "/bin/systemctl"
        _run([systemctl, "daemon-reload"])
        _run([systemctl, "enable", "etckeeper-manager.service"])
        _run([systemctl, "restart", "etckeeper-manager.service"])
        _run(
            [
                systemctl,
                "enable",
                "--now",
                "etckeeper-manager-rollback.timer",
            ]
        )
        _run([systemctl, "start", "etckeeper-manager-rollback.service"])
        print("Etckeeper Manager installed.")
        print(f"  Config: {MANAGER_CONFIG_PATH}")
        print(f"  Helper: {HELPER_BIN}")
        print("  Service: etckeeper-manager.service (enabled/started)")
        print("  Rollback timer: etckeeper-manager-rollback.timer")
        print(f"  LAN URL: http://<server-ip>:{port}/ (bind {host}:{port})")
        return 0
    except Exception as exc:
        print(f"Installation failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
