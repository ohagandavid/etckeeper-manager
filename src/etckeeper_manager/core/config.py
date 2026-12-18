"""Application settings loaded from TOML."""

from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping
from pathlib import Path

from pydantic import BaseModel, ConfigDict

DEFAULT_CONFIG_PATH = "/etc/etckeeper-manager/config.toml"


class Settings(BaseModel):
    """Runtime settings for the web application."""

    model_config = ConfigDict(frozen=True)

    app_name: str = "Etckeeper Manager"
    admin_username: str = "admin"
    admin_password_hash: str = ""
    session_secret: str = "dev-insecure-session-secret"
    host: str = "0.0.0.0"
    port: int = 8080
    cookie_secure: bool = False
    session_max_age_seconds: int = 43200
    helper_socket: str = "/run/etckeeper-manager/helper.sock"


def _section(data: Mapping[str, object], name: str) -> Mapping[str, object]:
    value = data.get(name)
    if isinstance(value, Mapping):
        return value
    return {}


def _str_value(section: Mapping[str, object], key: str, default: str) -> str:
    value = section.get(key, default)
    return value if isinstance(value, str) else default


def _int_value(section: Mapping[str, object], key: str, default: int) -> int:
    value = section.get(key, default)
    if isinstance(value, bool):
        return default
    return value if isinstance(value, int) else default


def _bool_value(section: Mapping[str, object], key: str, default: bool) -> bool:
    value = section.get(key, default)
    return value if isinstance(value, bool) else default


def load_settings(config_path: Path | None = None) -> Settings:
    """Load settings from TOML, returning defaults when the file is absent."""
    if config_path is None:
        config_path = Path(
            os.environ.get("ETCKEEPER_MANAGER_CONFIG", DEFAULT_CONFIG_PATH)
        )
    if not config_path.exists():
        return Settings()

    data = tomllib.loads(config_path.read_text(encoding="utf-8"))
    admin = _section(data, "admin")
    app = _section(data, "app")
    defaults = Settings()

    return Settings(
        admin_username=_str_value(admin, "username", defaults.admin_username),
        admin_password_hash=_str_value(
            admin, "password_hash", defaults.admin_password_hash
        ),
        session_secret=_str_value(app, "session_secret", defaults.session_secret),
        host=_str_value(app, "host", defaults.host),
        port=_int_value(app, "port", defaults.port),
        cookie_secure=_bool_value(app, "cookie_secure", defaults.cookie_secure),
        session_max_age_seconds=_int_value(
            app, "session_max_age_seconds", defaults.session_max_age_seconds
        ),
        helper_socket=_str_value(app, "helper_socket", defaults.helper_socket),
    )
