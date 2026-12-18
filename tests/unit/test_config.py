from pathlib import Path

from etckeeper_manager.core.config import Settings, load_settings


def test_load_settings_from_toml(tmp_path: Path) -> None:
    config = tmp_path / "config.toml"
    config.write_text(
        '[admin]\nusername = "boss"\npassword_hash = "scrypt$1$2$3$aa$bb"\n'
        '[app]\nsession_secret = "sekret"\nhost = "127.0.0.1"\nport = 9090\n'
        "cookie_secure = true\nsession_max_age_seconds = 60\n"
        'helper_socket = "/tmp/helper.sock"\n'
    )
    s = load_settings(config)
    assert s.admin_username == "boss"
    assert s.admin_password_hash == "scrypt$1$2$3$aa$bb"
    assert s.helper_socket == "/tmp/helper.sock"
    assert (s.host, s.port, s.cookie_secure, s.session_max_age_seconds) == (
        "127.0.0.1",
        9090,
        True,
        60,
    )


def test_load_settings_env_path_and_missing_file(monkeypatch, tmp_path: Path) -> None:
    missing = tmp_path / "missing.toml"
    monkeypatch.setenv("ETCKEEPER_MANAGER_CONFIG", str(missing))
    assert load_settings().app_name == "Etckeeper Manager"


def test_settings_defaults() -> None:
    s = Settings()
    assert s.host == "0.0.0.0"
    assert s.port == 8080
    assert s.helper_socket == "/run/etckeeper-manager/helper.sock"
