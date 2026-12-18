"""FastAPI application factory and uvicorn entrypoint."""

from __future__ import annotations

import logging
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from starlette.responses import RedirectResponse, Response
from starlette.templating import Jinja2Templates

from etckeeper_manager.core.config import Settings, load_settings
from etckeeper_manager.helper_client import (
    HelperClient,
    HelperUnavailableError,
    UnixSocketHelperClient,
)
from etckeeper_manager.web import routes
from etckeeper_manager.web.deps import AuthenticationRequired, render_template

logger = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    helper: HelperClient | None = None,
) -> FastAPI:
    """Build the web application with its middleware and routers."""
    resolved_settings = settings if settings is not None else load_settings()
    resolved_helper = (
        helper
        if helper is not None
        else UnixSocketHelperClient(socket_path=resolved_settings.helper_socket)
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
        if is_htmx:
            return Response(
                status_code=401,
                headers={"HX-Redirect": "/login"},
            )
        if request.method == "GET":
            return RedirectResponse("/login", status_code=303)
        return JSONResponse({"detail": "Authentication required"}, status_code=401)

    @app.exception_handler(HelperUnavailableError)
    async def helper_unavailable_handler(
        request: Request, exc: HelperUnavailableError
    ) -> Response:
        logger.warning("Privileged helper unavailable: %s", exc)
        message = (
            "The privileged helper is unavailable. Verify that the root bootstrap "
            "has been run and the helper service is running."
        )
        if request.headers.get("HX-Request", "").lower() == "true":
            return Response(message, status_code=503, media_type="text/html")
        return render_template(
            request,
            "error.html",
            {"error": message},
            status_code=503,
        )

    for router in routes.get_routers():
        app.include_router(router)
    return app


def main() -> None:
    """Run the web app with configured bind address and port."""
    settings = load_settings()
    app = create_app(settings)
    uvicorn.run(app, host=settings.host, port=settings.port)
