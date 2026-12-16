"""FastAPI application factory and uvicorn entrypoint."""

from __future__ import annotations

from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from starlette.responses import RedirectResponse, Response
from starlette.templating import Jinja2Templates

from etckeeper_manager.core.config import Settings, load_settings
from etckeeper_manager.helper_client import HelperClient, SudoHelperClient
from etckeeper_manager.web import routes
from etckeeper_manager.web.deps import AuthenticationRequired


def create_app(
    settings: Settings | None = None,
    helper: HelperClient | None = None,
) -> FastAPI:
    """Build the web application with its middleware and routers."""
    resolved_settings = settings if settings is not None else load_settings()
    resolved_helper = (
        helper
        if helper is not None
        else SudoHelperClient(command=resolved_settings.helper_command)
    )
    app = FastAPI(title=resolved_settings.app_name)
    app.state.settings = resolved_settings
    app.state.helper = resolved_helper
    web_dir = Path(__file__).resolve().parent / "web"
    app.state.templates = Jinja2Templates(directory=str(web_dir / "templates"))
    app.add_middleware(
        SessionMiddleware,
        secret_key=resolved_settings.session_secret,
        max_age=resolved_settings.session_max_age_seconds,
        same_site="lax",
        https_only=resolved_settings.cookie_secure,
    )
    app.mount(
        "/static",
        StaticFiles(directory=str(web_dir / "static")),
        name="static",
    )

    @app.exception_handler(AuthenticationRequired)
    async def authentication_required_handler(
        request: Request, exc: AuthenticationRequired
    ) -> Response:
        is_htmx = request.headers.get("HX-Request", "").lower() == "true"
        if request.method == "GET" and not is_htmx:
            return RedirectResponse("/login", status_code=303)
        return JSONResponse({"detail": "Authentication required"}, status_code=401)

    for router in routes.get_routers():
        app.include_router(router)
    return app


def main() -> None:
    """Run the web app with configured bind address and port."""
    settings = load_settings()
    app = create_app(settings)
    uvicorn.run(app, host=settings.host, port=settings.port)
