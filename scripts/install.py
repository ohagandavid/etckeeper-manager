#!/usr/bin/env python3
"""One-time root bootstrap for Etckeeper Manager (stdlib-only, Python 3.11+)."""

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
HELPER_LIB_DIR = Path("/usr/local/lib/etckeeper-manager")
HELPER_PACKAGE_DIR = HELPER_LIB_DIR / "etckeeper_manager"
HELPER_BIN = Path("/usr/local/libexec/etckeeper-manager-helper")
MANAGER_CONFIG_DIR = Path("/etc/etckeeper-manager")
LEGACY_CONFIG_PATH = MANAGER_CONFIG_DIR / "config.toml"
LEGACY_APP_UNIT = Path("/etc/systemd/system/etckeeper-manager.service")
HELPER_ENV_PATH = MANAGER_CONFIG_DIR / "helper.env"
SUDOERS_DROPIN = Path("/etc/sudoers.d/etckeeper-manager")
TMPFILES_PATH = Path("/etc/tmpfiles.d/etckeeper-manager.conf")
STATE_DIR = Path("/var/lib/etckeeper-manager")
RUN_DIR = Path("/run/etckeeper-manager")
SYSTEMD_DIR = Path("/etc/systemd/system")
ETCKEEPER_DIR = Path("/etc/etckeeper")
ETCKEEPER_CONF = ETCKEEPER_DIR / "etckeeper.conf"
MANAGER_GROUP = "etckeeper-manager"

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
        "# Etckeeper Manager configuration\n[admin]\n"
        f"username = {_toml_string(username)}\n"
        f"password_hash = {_toml_string(password_hash)}\n\n"
        "[app]\n"
        f"session_secret = {_toml_string(session_secret)}\n"
        f"host = {_toml_string(host)}\n"
        f"port = {port}\ncookie_secure = {'true' if cookie_secure else 'false'}\n"
        f"session_max_age_seconds = {session_max_age_seconds}\n"
    )


def _run(argv: Sequence[str]) -> None:
    subprocess.run(list(argv), check=True)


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
        temp_path.unlink(missing_ok=True)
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
            os.chmod(path, 0o755 if path.stat().st_mode & 0o111 else 0o644)


def _copy_tree(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dst, dirs_exist_ok=True, ignore=IGNORE_PATTERNS)
    _own_root_tree(dst)


def _copy_file(src: Path, dst: Path, mode: int = 0o644) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temp_name = tempfile.mkstemp(prefix=f".{dst.name}.", dir=dst.parent)
    temp_path = Path(temp_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(src.read_bytes())
            handle.flush()
            os.fsync(handle.fileno())
        os.chown(temp_path, 0, 0)
        os.chmod(temp_path, mode)
        os.replace(temp_path, dst)
    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise


def _check_prerequisites() -> None:
    if shutil.which("etckeeper") is None or shutil.which("git") is None:
        raise RuntimeError("etckeeper and git executables are required")
    if not Path("/etc/.git").is_dir():
        raise RuntimeError("/etc/.git is missing or not a directory")
    if not ETCKEEPER_CONF.is_file():
        raise RuntimeError(f"{ETCKEEPER_CONF} is missing; install etckeeper first")
    text = ETCKEEPER_CONF.read_text(encoding="utf-8")
    if re.search(r"^\s*VCS\s*=\s*['\"]?git['\"]?\s*$", text, re.MULTILINE) is None:
        raise RuntimeError('etckeeper must be configured with VCS="git"')


def _ensure_group() -> grp.struct_group:
    try:
        return grp.getgrnam(MANAGER_GROUP)
    except KeyError:
        groupadd = shutil.which("groupadd") or "/usr/sbin/groupadd"
        _run([groupadd, "--system", MANAGER_GROUP])
        return grp.getgrnam(MANAGER_GROUP)


def _add_operator_to_group(username: str, group: grp.struct_group) -> None:
    user = pwd.getpwnam(username)
    if group.gr_gid in os.getgrouplist(username, user.pw_gid):
        return
    usermod = shutil.which("usermod") or "/usr/sbin/usermod"
    _run([usermod, "-a", "-G", MANAGER_GROUP, username])


def _parse_config(text: str) -> dict[str, object]:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _read_config(path: Path) -> dict[str, object]:
    try:
        return _parse_config(path.read_text(encoding="utf-8"))
    except OSError:
        return {}


def _section(data: dict[str, object], name: str) -> dict[str, object]:
    value = data.get(name)
    return value if isinstance(value, dict) else {}


def _prompt_credentials(default_username: str = "admin") -> tuple[str, str]:
    username = (
        input(f"Admin username [{default_username}]: ").strip() or default_username
    )
    while True:
        password = getpass.getpass("Admin password (minimum 12 chars): ")
        if len(password) < 12:
            print("Password must be at least 12 characters.", file=sys.stderr)
            continue
        confirm = getpass.getpass("Confirm password: ")
        if password != confirm:
            print("Passwords do not match.", file=sys.stderr)
            continue
        return username, password


def _open_parent_dir_fd(path: Path, owner: tuple[int, int] | None) -> int:
    """Open path's parent directory without following any symlink components."""
    normalized = Path(os.path.normpath(str(path.expanduser())))
    if not normalized.is_absolute() or not normalized.name:
        raise ValueError("config path must be an absolute file path")
    parent_parts = normalized.parent.parts[1:]
    try:
        directory_fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    except OSError as exc:
        raise RuntimeError(f"cannot open filesystem root: {exc}") from exc
    try:
        for index, part in enumerate(parent_parts):
            is_final = index == len(parent_parts) - 1
            try:
                child_fd = os.open(
                    part,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                    dir_fd=directory_fd,
                )
            except FileNotFoundError:
                os.mkdir(part, 0o700, dir_fd=directory_fd)
                child_fd = os.open(
                    part,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                    dir_fd=directory_fd,
                )
                if owner is not None:
                    os.fchown(child_fd, owner[0], owner[1])
                os.fchmod(child_fd, 0o700 if (is_final or part == ".config") else 0o755)
            except OSError as exc:
                raise RuntimeError(
                    f"unsafe config parent component {part!r}: {exc}"
                ) from exc
            if owner is not None and (is_final or part == ".config"):
                component_stat = os.fstat(child_fd)
                if component_stat.st_uid != owner[0]:
                    os.close(child_fd)
                    raise RuntimeError(
                        f"config parent {part!r} is not owned by the operator"
                    )
            if is_final:
                os.fchmod(child_fd, 0o700)
            os.close(directory_fd)
            directory_fd = child_fd
        return directory_fd
    except BaseException:
        os.close(directory_fd)
        raise


def _read_regular_at(
    parent_fd: int, name: str, owner: tuple[int, int] | None = None
) -> str | None:
    try:
        file_fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent_fd)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise RuntimeError(f"unsafe config file {name!r}: {exc}") from exc
    try:
        file_stat = os.fstat(file_fd)
        if not stat.S_ISREG(file_stat.st_mode):
            raise RuntimeError(f"config path {name!r} is not a regular file")
        if owner is not None:
            if file_stat.st_uid != owner[0] or file_stat.st_gid != owner[1]:
                os.fchown(file_fd, owner[0], owner[1])
            if stat.S_IMODE(file_stat.st_mode) != 0o600:
                os.fchmod(file_fd, 0o600)
        with os.fdopen(file_fd, "r", encoding="utf-8") as handle:
            file_fd = -1
            return handle.read()
    finally:
        if file_fd >= 0:
            os.close(file_fd)


def _write_regular_at(
    parent_fd: int,
    name: str,
    content: str,
    owner: tuple[int, int] | None,
) -> None:
    temp_name = f".{name}.{secrets.token_hex(8)}"
    file_fd = os.open(
        temp_name,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
        0o600,
        dir_fd=parent_fd,
    )
    try:
        with os.fdopen(file_fd, "w", encoding="utf-8", closefd=False) as handle:
            handle.write(content)
            handle.flush()
            os.fsync(file_fd)
        if owner is not None:
            os.fchown(file_fd, owner[0], owner[1])
        os.fchmod(file_fd, 0o600)
    except BaseException:
        os.close(file_fd)
        try:
            os.unlink(temp_name, dir_fd=parent_fd)
        except FileNotFoundError:
            pass
        raise
    os.close(file_fd)
    try:
        os.replace(temp_name, name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
    except BaseException:
        try:
            os.unlink(temp_name, dir_fd=parent_fd)
        except FileNotFoundError:
            pass
        raise


def _remove_legacy_config(existing_path: Path | None, path: Path) -> None:
    if existing_path is None:
        return
    if os.path.normpath(os.path.abspath(str(existing_path))) == os.path.normpath(
        os.path.abspath(str(path))
    ):
        return
    existing_path.unlink(missing_ok=True)


def create_config(
    path: Path,
    existing_path: Path | None = None,
    *,
    reset_admin: bool = False,
    owner: tuple[int, int] | None = None,
) -> tuple[str, int]:
    """Create a user config, migrating settings when a prior config exists."""
    normalized_path = Path(os.path.normpath(str(path.expanduser())))
    parent_fd = _open_parent_dir_fd(normalized_path, owner)
    try:
        destination_text = _read_regular_at(parent_fd, normalized_path.name, owner)
        destination_exists = destination_text is not None
        legacy_text: str | None = None
        if (
            not destination_exists
            and existing_path is not None
            and existing_path.is_file()
        ):
            try:
                legacy_text = existing_path.read_text(encoding="utf-8")
            except OSError:
                legacy_text = None
        source_text = destination_text if destination_exists else legacy_text
        existing = _parse_config(source_text) if source_text is not None else {}
        admin, app = _section(existing, "admin"), _section(existing, "app")
        if destination_exists and not reset_admin:
            _remove_legacy_config(existing_path, normalized_path)
            return _config_bind(app)
        if legacy_text is not None and not reset_admin:
            _write_regular_at(parent_fd, normalized_path.name, legacy_text, owner)
            _remove_legacy_config(existing_path, normalized_path)
            return _config_bind(app)
        username_default = (
            admin.get("username") if isinstance(admin.get("username"), str) else "admin"
        )
        username, password = _prompt_credentials(username_default)
        session_secret = app.get("session_secret")
        host, port = _config_bind(app)
        content = render_config_toml(
            username=username,
            password_hash=hash_password(password),
            session_secret=session_secret
            if isinstance(session_secret, str) and session_secret
            else secrets.token_urlsafe(48),
            host=host,
            port=port,
            cookie_secure=app.get("cookie_secure")
            if isinstance(app.get("cookie_secure"), bool)
            else False,
            session_max_age_seconds=app.get("session_max_age_seconds")
            if isinstance(app.get("session_max_age_seconds"), int)
            else 43200,
        )
        _write_regular_at(parent_fd, normalized_path.name, content, owner)
        _remove_legacy_config(existing_path, normalized_path)
        return host, port
    finally:
        os.close(parent_fd)


def _config_bind(app: dict[str, object]) -> tuple[str, int]:
    host = (
        app.get("host")
        if isinstance(app.get("host"), str) and app.get("host")
        else "0.0.0.0"
    )
    port_value = app.get("port")
    port = (
        port_value
        if isinstance(port_value, int) and not isinstance(port_value, bool)
        else 8080
    )
    return host, port


def _install_helper() -> None:
    HELPER_LIB_DIR.mkdir(parents=True, exist_ok=True)
    os.chown(HELPER_LIB_DIR, 0, 0)
    os.chmod(HELPER_LIB_DIR, 0o755)
    staging_dir = HELPER_LIB_DIR / f".etckeeper_manager.{os.getpid()}"
    if staging_dir.exists():
        shutil.rmtree(staging_dir)
    try:
        staging_dir.mkdir(mode=0o755)
        _copy_tree(
            PROJECT_ROOT / "src" / "etckeeper_manager" / "helper",
            staging_dir / "helper",
        )
        _write_text_root(
            staging_dir / "__init__.py",
            '"""Installed stdlib-only helper package."""\n',
            0o644,
        )
        _own_root_tree(staging_dir)
        backup_dir = HELPER_LIB_DIR / f".etckeeper_manager.old.{os.getpid()}"
        if backup_dir.exists():
            shutil.rmtree(backup_dir)
        had_existing = HELPER_PACKAGE_DIR.exists()
        if had_existing:
            os.replace(HELPER_PACKAGE_DIR, backup_dir)
        try:
            os.replace(staging_dir, HELPER_PACKAGE_DIR)
        except BaseException:
            if had_existing and backup_dir.exists():
                os.replace(backup_dir, HELPER_PACKAGE_DIR)
            raise
        if had_existing:
            shutil.rmtree(backup_dir, ignore_errors=True)
    except BaseException:
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise
    HELPER_BIN.parent.mkdir(parents=True, exist_ok=True)
    os.chown(HELPER_BIN.parent, 0, 0)
    os.chmod(HELPER_BIN.parent, 0o755)
    wrapper = (
        "#!/bin/sh\nset -eu\n"
        "exec /usr/bin/python3 -I -c 'import sys; "
        'sys.path.insert(0, "/usr/local/lib/etckeeper-manager"); '
        "from etckeeper_manager.helper.cli import main; "
        'raise SystemExit(main())\' "$@"\n'
    )
    _write_text_root(HELPER_BIN, wrapper, 0o755)


def _install_hooks() -> None:
    hook_source = PROJECT_ROOT / "packaging" / "hooks"
    hooks = (
        "pre-commit.d/05rollback-guard",
        "pre-install.d/05rollback-guard",
        "pre-install.d/90manager-record-head",
        "post-install.d/90manager-tag-apt",
    )
    for relative in hooks:
        _copy_file(hook_source / relative, ETCKEEPER_DIR / relative, 0o755)


def _install_systemd() -> None:
    SYSTEMD_DIR.mkdir(parents=True, exist_ok=True)
    for name in (
        "etckeeper-manager-helper.service",
        "etckeeper-manager-rollback.service",
        "etckeeper-manager-rollback.timer",
    ):
        _copy_file(PROJECT_ROOT / "packaging" / "systemd" / name, SYSTEMD_DIR / name)
    _write_text_root(
        TMPFILES_PATH, "d /run/etckeeper-manager 0750 root etckeeper-manager -\n", 0o644
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Bootstrap Etckeeper Manager helper and system files."
    )
    parser.add_argument(
        "--reset-admin",
        action="store_true",
        help="Prompt for a new admin username/password and rewrite config",
    )
    parser.add_argument("--user", help="Operator account that will run the app")
    args = parser.parse_args(argv)
    if os.geteuid() != 0:
        print("This installer must be run as root.", file=sys.stderr)
        return 1
    try:
        username = args.user or os.environ.get("SUDO_USER")
        if not username:
            raise RuntimeError(
                "operator username is required; pass --user or run through a root "
                "bootstrap environment with SUDO_USER set"
            )
        try:
            operator = pwd.getpwnam(username)
        except KeyError as exc:
            raise RuntimeError(f"operator account {username!r} does not exist") from exc
        _check_prerequisites()
        loginctl = shutil.which("loginctl")
        if not loginctl:
            raise RuntimeError("loginctl is required to enable lingering")
        group = _ensure_group()
        _add_operator_to_group(username, group)
        MANAGER_CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        os.chown(MANAGER_CONFIG_DIR, 0, 0)
        os.chmod(MANAGER_CONFIG_DIR, 0o755)
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        os.chown(STATE_DIR, 0, 0)
        os.chmod(STATE_DIR, 0o700)
        RUN_DIR.mkdir(parents=True, exist_ok=True)
        os.chown(RUN_DIR, 0, group.gr_gid)
        os.chmod(RUN_DIR, 0o750)
        helper_env = f"ETCKEEPER_MANAGER_ALLOWED_UID={operator.pw_uid}\n"
        _write_text_root(HELPER_ENV_PATH, helper_env, 0o644)
        config_path = Path(operator.pw_dir) / ".config/etckeeper-manager/config.toml"
        host, port = create_config(
            config_path,
            LEGACY_CONFIG_PATH,
            reset_admin=args.reset_admin,
            owner=(operator.pw_uid, operator.pw_gid),
        )
        SUDOERS_DROPIN.unlink(missing_ok=True)
        _install_helper()
        _install_hooks()
        systemctl = shutil.which("systemctl") or "/bin/systemctl"
        if LEGACY_APP_UNIT.exists():
            _run([systemctl, "stop", "etckeeper-manager.service"])
            _run([systemctl, "disable", "etckeeper-manager.service"])
            LEGACY_APP_UNIT.unlink(missing_ok=True)
        _install_systemd()
        _run([systemctl, "daemon-reload"])
        _run([systemctl, "enable", "etckeeper-manager-helper.service"])
        _run([systemctl, "restart", "etckeeper-manager-helper.service"])
        _run([systemctl, "enable", "etckeeper-manager-rollback.timer"])
        _run([systemctl, "restart", "etckeeper-manager-rollback.timer"])
        _run([systemctl, "start", "etckeeper-manager-rollback.service"])
        _run([loginctl, "enable-linger", username])
        print("Etckeeper Manager system bootstrap complete.")
        print(f"  User config: {config_path}")
        print(f"  Helper socket: {RUN_DIR / 'helper.sock'}")
        print(f"  Helper: {HELPER_BIN}")
        print(
            f"  Next: as {username}, run python3 scripts/deploy.py "
            "from the project checkout."
        )
        print(
            f"  LAN URL after deployment: http://<server-ip>:{port}/ "
            f"(bind {host}:{port})"
        )
        return 0
    except Exception as exc:
        print(f"Installation failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
