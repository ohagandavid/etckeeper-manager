from types import SimpleNamespace

import pytest
from starlette.middleware.sessions import SessionMiddleware
from starlette.templating import Jinja2Templates

from etckeeper_manager import main as main_module
from etckeeper_manager.core.config import Settings
from etckeeper_manager.main import create_app


def test_main_runs_uvicorn_with_loaded_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(host="127.0.0.1", port=9123)
    calls: dict[str, object] = {}
    app = object()

    monkeypatch.setattr(main_module, "load_settings", lambda: settings)

    def fake_create_app(value: Settings) -> object:
        calls["settings"] = value
        return app

    monkeypatch.setattr(main_module, "create_app", fake_create_app)

    def fake_run(application: object, *, host: str, port: int) -> None:
        calls.update(application=application, host=host, port=port)

    monkeypatch.setattr(main_module.uvicorn, "run", fake_run)

    main_module.main()

    assert calls == {
        "settings": settings,
        "application": app,
        "host": "127.0.0.1",
        "port": 9123,
    }


def test_create_app_builds_default_helper_and_middleware(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(
        helper_socket="/tmp/test-helper.sock",
        session_secret="session-secret",
        session_max_age_seconds=123,
        cookie_secure=True,
    )
    created: dict[str, object] = {}

    class FakeHelperClient:
        def __init__(self, *, socket_path: str) -> None:
            created["socket_path"] = socket_path

    monkeypatch.setattr(main_module, "load_settings", lambda: settings)
    monkeypatch.setattr(main_module, "UnixSocketHelperClient", FakeHelperClient)

    app = create_app()

    assert app.state.settings == settings
    assert isinstance(app.state.helper, FakeHelperClient)
    assert isinstance(app.state.templates, Jinja2Templates)
    assert created["socket_path"] == "/tmp/test-helper.sock"
    assert app.title == settings.app_name
    assert app.url_path_for("login_page") == "/login"
    paths = {getattr(route, "path", None) for route in app.routes}
    assert "/static" in paths

    session_middleware = [
        middleware
        for middleware in app.user_middleware
        if middleware.cls is SessionMiddleware
    ]
    assert len(session_middleware) == 1
    assert session_middleware[0].kwargs == {
        "secret_key": "session-secret",
        "max_age": 123,
        "same_site": "lax",
        "https_only": True,
    }


def test_create_app_uses_injected_dependencies() -> None:
    settings = Settings(app_name="Injected")
    helper = SimpleNamespace(name="helper")
    app = create_app(settings=settings, helper=helper)  # type: ignore[arg-type]
    assert app.state.settings is settings
    assert app.state.helper is helper
    assert app.title == "Injected"
