from httpx import AsyncClient

from etckeeper_manager.helper.errors import HelperError
from tests.support import hidden_csrf

STATUS = {
    "head": {
        "sha": "a" * 40,
        "short": "aaaaaaa",
        "subject": "init",
        "author_name": "A",
        "author_email": "a@b",
        "committed_at": "2026-12-16T00:00:00+00:00",
        "tags": [],
    },
    "branch": "main",
    "dirty_paths": [],
    "rollback": {
        "id": "r1",
        "target_commit": "b" * 40,
        "target_short": "bbbbbbb",
        "scope": "files",
        "paths": ["a.conf"],
        "timeout_seconds": 900,
        "started_at": 100,
        "expires_at": 1000,
        "remaining_seconds": 300,
        "server_now": 700,
    },
    "apt_tag_enabled": True,
}


async def test_rollback_start_and_banner(
    client: AsyncClient, fake_helper, login
) -> None:
    fake_helper.responses.update(
        {
            "status": STATUS,
            "tree": {"ref": "HEAD", "paths": []},
            "commits": {"commits": [], "has_more": False},
            "rollback_start": {"rollback": STATUS["rollback"]},
        }
    )
    await login(client)
    page = await client.get("/")
    csrf = hidden_csrf(page.text)
    assert (
        "Temporary rollback active" in page.text
        and 'id="rollback-countdown"' in page.text
    )
    r = await client.post(
        "/rollback/start",
        data={
            "target_ref": "b" * 40,
            "scope": "files",
            "paths": ["a.conf"],
            "timeout_minutes": "15",
            "csrf_token": csrf,
        },
    )
    assert r.status_code == 303
    start_call = [p for op, p in fake_helper.calls if op == "rollback_start"][-1]
    assert start_call == {
        "target_ref": "b" * 40,
        "scope": "files",
        "paths": ["a.conf"],
        "timeout_seconds": 900,
    }


async def test_rollback_end_deviations_require_confirmation(
    client: AsyncClient, fake_helper, login
) -> None:
    calls = {"end": 0}

    def end(params):
        calls["end"] += 1
        if calls["end"] == 1:
            raise HelperError("ROLLBACK_DEVIATIONS", "changed", {"paths": ["a.conf"]})
        return {"backup_path": None}

    fake_helper.responses.update(
        {
            "status": STATUS,
            "tree": {"ref": "HEAD", "paths": []},
            "commits": {"commits": [], "has_more": False},
            "rollback_end": end,
        }
    )
    await login(client)
    csrf = hidden_csrf((await client.get("/")).text)
    r = await client.post("/rollback/end", data={"csrf_token": csrf})
    assert r.status_code == 409 and "a.conf" in r.text and 'value="true"' in r.text
    r = await client.post(
        "/rollback/end",
        data={"force": "true", "csrf_token": csrf},
    )
    assert r.status_code == 303
