from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from starlette.requests import Request
from starlette.responses import Response

from etckeeper_manager.core.config import Settings
from etckeeper_manager.web.deps import (
    AuthenticationRequired,
    ensure_csrf_token,
    get_helper,
    get_settings,
    get_templates,
    render_template,
    require_admin,
    require_csrf,
    verify_csrf,
)

HELPER_SENTINEL = object()
TEMPLATES_SENTINEL = object()


def make_request(session: dict[str, object] | None = None) -> Request:
    settings = Settings()
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": [],
            "session": session if session is not None else {},
            "app": SimpleNamespace(
                state=SimpleNamespace(
                    settings=settings,
                    helper=HELPER_SENTINEL,
                    templates=TEMPLATES_SENTINEL,
                )
            ),
        }
    )
    return request


def test_app_state_accessors() -> None:
    request = make_request()
    assert get_settings(request) is request.app.state.settings
    assert get_helper(request) is HELPER_SENTINEL
    assert get_templates(request) is TEMPLATES_SENTINEL


def test_require_admin_accepts_only_boolean_true() -> None:
    require_admin(make_request({"authenticated": True}))
    sessions: list[dict[str, object]] = [
        {},
        {"authenticated": False},
        {"authenticated": "true"},
        {"authenticated": 1},
    ]
    for session in sessions:
        with pytest.raises(AuthenticationRequired):
            require_admin(make_request(session))


def test_ensure_csrf_token_creates_and_reuses_token() -> None:
    session: dict[str, object] = {}
    request = make_request(session)
    first = ensure_csrf_token(request)
    assert first and session["csrf_token"] == first
    assert ensure_csrf_token(request) == first

    request_empty = make_request({"csrf_token": ""})
    replacement = ensure_csrf_token(request_empty)
    assert replacement
    assert request_empty.session["csrf_token"] == replacement

    request_non_string = make_request({"csrf_token": 123})
    new_token = ensure_csrf_token(request_non_string)
    assert isinstance(new_token, str) and new_token
    assert request_non_string.session["csrf_token"] == new_token


@pytest.mark.parametrize(
    ("session", "supplied"),
    [
        ({}, "token"),
        ({"csrf_token": ""}, "token"),
        ({"csrf_token": "token"}, None),
        ({"csrf_token": "token"}, ""),
        ({"csrf_token": "token"}, "wrong"),
        ({"csrf_token": "token"}, "é"),
        ({"csrf_token": 123}, "123"),
    ],
)
def test_verify_csrf_rejects_missing_mismatched_or_malformed(
    session: dict[str, object], supplied: str | None
) -> None:
    with pytest.raises(HTTPException) as exc:
        verify_csrf(make_request(session), supplied)
    assert exc.value.status_code == 403
    assert exc.value.detail == "Invalid CSRF token"


def test_verify_csrf_accepts_matching_token() -> None:
    verify_csrf(make_request({"csrf_token": "secret"}), "secret")


async def test_require_csrf_reads_form_token() -> None:
    class FormRequest:
        def __init__(self, data: dict[str, object]) -> None:
            self.session = {"csrf_token": "secret"}
            self._data = data

        async def form(self) -> dict[str, object]:
            return self._data

    await require_csrf(FormRequest({"csrf_token": "secret"}))  # type: ignore[arg-type]

    for data in (
        {"csrf_token": "wrong"},
        {"csrf_token": ["secret"]},
        {},
    ):
        with pytest.raises(HTTPException) as exc:
            await require_csrf(FormRequest(data))  # type: ignore[arg-type]
        assert exc.value.status_code == 403
        assert exc.value.detail == "Invalid CSRF token"


def test_render_template_merges_context_and_sets_status() -> None:
    captured: dict[str, object] = {}

    class FakeTemplates:
        def TemplateResponse(
            self,
            request: Request,
            name: str,
            context: dict[str, object],
            *,
            status_code: int = 200,
        ) -> Response:
            captured.update(
                request=request,
                name=name,
                context=context,
                status_code=status_code,
            )
            return Response(status_code=status_code)

    settings = Settings(app_name="Custom App")
    session: dict[str, object] = {}
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": [],
            "session": session,
            "app": SimpleNamespace(
                state=SimpleNamespace(
                    settings=settings,
                    helper=None,
                    templates=FakeTemplates(),
                )
            ),
        }
    )

    response = render_template(
        request,
        "page.html",
        {"item": "value"},
        status_code=201,
    )

    assert response.status_code == 201
    assert captured["request"] is request
    assert captured["name"] == "page.html"
    assert captured["status_code"] == 201
    context = captured["context"]
    assert isinstance(context, dict)
    assert context["app_name"] == "Custom App"
    assert context["item"] == "value"
    assert context["csrf_token"] == session["csrf_token"]
