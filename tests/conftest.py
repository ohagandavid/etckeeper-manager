from collections.abc import AsyncIterator, Awaitable, Callable

import pytest
from httpx import ASGITransport, AsyncClient

from etckeeper_manager.core.auth import hash_password
from etckeeper_manager.core.config import Settings
from etckeeper_manager.main import create_app
from tests.fakes import FakeHelper
from tests.support import hidden_csrf

PASSWORD = "test-password"


@pytest.fixture
def settings() -> Settings:
    return Settings(
        admin_username="admin",
        admin_password_hash=hash_password(PASSWORD),
        session_secret="test-session-secret-not-for-production",
    )


@pytest.fixture
def fake_helper() -> FakeHelper:
    return FakeHelper()


@pytest.fixture
def app(settings: Settings, fake_helper: FakeHelper):
    return create_app(settings=settings, helper=fake_helper)


@pytest.fixture
async def client(app) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as async_client:
        yield async_client


@pytest.fixture
def login() -> Callable[[AsyncClient], Awaitable[None]]:
    async def do_login(client: AsyncClient) -> None:
        page = await client.get("/login")
        assert page.status_code == 200
        csrf = hidden_csrf(page.text)
        response = await client.post(
            "/login",
            data={
                "username": "admin",
                "password": PASSWORD,
                "csrf_token": csrf,
            },
        )
        assert response.status_code == 303
        assert response.headers["location"] == "/"

    return do_login
