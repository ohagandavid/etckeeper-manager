#!/usr/bin/env python3
"""Deploy the app as the current user from this checkout (stdlib-only)."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_PATH = PROJECT_ROOT / "packaging" / "systemd" / "etckeeper-manager.service"


def _run(argv: Sequence[str], *, cwd: Path | None = None) -> None:
    subprocess.run(list(argv), cwd=cwd, check=True)


def _unit_path(path: Path) -> str:
    text = str(path)
    if any(character in text for character in ("%", '"', "'", "\\", "\x00")) or any(
        character.isspace() for character in text
    ):
        raise ValueError(f"unsafe path for systemd unit: {text!r}")
    return text


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Deploy Etckeeper Manager in the current user's session."
    )
    parser.add_argument(
        "--config",
        type=Path,
        help="App config path (default: ~/.config/etckeeper-manager/config.toml)",
    )
    args = parser.parse_args(argv)
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        print("Run deploy.py as the unprivileged operator, not root.", file=sys.stderr)
        return 1
    config_path = (
        (args.config or (Path.home() / ".config/etckeeper-manager/config.toml"))
        .expanduser()
        .resolve()
    )
    try:
        app_dir = _unit_path(PROJECT_ROOT.resolve())
        config_text = _unit_path(config_path)
        scripts_dir = str(PROJECT_ROOT / "scripts")
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        import install

        if not config_path.exists():
            install.create_config(config_path)
        _run(
            ["uv", "sync", "--frozen", "--no-dev", "--python", "3.12"], cwd=PROJECT_ROOT
        )
        unit_dir = Path.home() / ".config/systemd/user"
        unit_path = unit_dir / "etckeeper-manager.service"
        unit_dir.mkdir(parents=True, exist_ok=True)
        template = TEMPLATE_PATH.read_text(encoding="utf-8")
        rendered = template.replace("@APP_DIR@", app_dir).replace(
            "@CONFIG_PATH@", config_text
        )
        temp_fd, temp_name = tempfile.mkstemp(
            prefix=".etckeeper-manager.service.", dir=unit_dir
        )
        try:
            with os.fdopen(temp_fd, "w", encoding="utf-8") as handle:
                handle.write(rendered)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(temp_name, 0o644)
            os.replace(temp_name, unit_path)
        except BaseException:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass
            raise
        _run(["systemctl", "--user", "daemon-reload"])
        _run(["systemctl", "--user", "enable", "etckeeper-manager.service"])
        _run(["systemctl", "--user", "restart", "etckeeper-manager.service"])
    except Exception as exc:
        print(f"Deployment failed: {exc}", file=sys.stderr)
        return 1
    print("Etckeeper Manager deployed for the current user.")
    print(f"  Config: {config_path}")
    print(f"  Unit: {unit_path}")
    print("  Service: etckeeper-manager.service (enabled/restarted)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
