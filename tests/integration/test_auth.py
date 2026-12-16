from httpx import AsyncClient

from tests.support import hidden_csrf


async def test_unauth_redirect_and_htmx_401(client: AsyncClient) -> None:
    r = await client.get("/")
    assert r.status_code == 303 and r.headers["location"] == "/login"
    r = await client.get("/", headers={"HX-Request": "true"})
    assert r.status_code == 401
    r = await client.post("/logout")
    assert r.status_code == 401


async def test_login_logout_and_csrf(client: AsyncClient, fake_helper, login) -> None:
    fake_helper.responses.update(
        {
            "status": {
                "head": None,
                "branch": "main",
                "dirty_paths": [],
                "rollback": None,
                "apt_tag_enabled": True,
            },
            "tree": {"ref": "HEAD", "paths": []},
            "commits": {"commits": [], "has_more": False},
        }
    )
    page = await client.get("/login")
    assert page.status_code == 200 and "csrf_token" in page.text
    bad = await client.post(
        "/login",
        data={"username": "admin", "password": "wrong", "csrf_token": "x"},
    )
    assert bad.status_code == 403
    await login(client)
    assert (await client.get("/")).status_code == 200
    home = await client.get("/")
    csrf = hidden_csrf(home.text)
    assert (
        await client.post("/logout", data={"csrf_token": "wrong"})
    ).status_code == 403
    r = await client.post("/logout", data={"csrf_token": csrf})
    assert r.status_code == 303 and r.headers["location"] == "/login"
    assert (await client.get("/")).status_code == 303
