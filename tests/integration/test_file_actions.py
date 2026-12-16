from httpx import AsyncClient

from etckeeper_manager.helper.errors import HelperError
from tests.support import hidden_csrf


async def test_edit_and_restore_success(
    client: AsyncClient, fake_helper, login
) -> None:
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
            "file_content": {
                "path": "a.conf",
                "ref": "HEAD",
                "kind": "file",
                "content": "x",
                "size": 1,
                "mode": "100644",
                "editable": True,
                "truncated": False,
            },
            "edit_file": {"sha": "c" * 40, "subject": "edit a"},
            "restore_file": {"sha": "d" * 40, "subject": "restore a"},
        }
    )
    await login(client)
    page = await client.get("/", params={"path": "a.conf"})
    csrf = hidden_csrf(page.text)
    r = await client.post(
        "/files/edit",
        data={
            "path": "a.conf",
            "content": "new\n",
            "message": "",
            "csrf_token": csrf,
        },
    )
    assert r.status_code == 303 and "path=a.conf" in r.headers["location"]
    assert any(
        op == "edit_file" and p["message"] == "Edit a.conf via etckeeper-manager"
        for op, p in fake_helper.calls
    )
    r = await client.post(
        "/files/restore",
        data={
            "path": "a.conf",
            "source_ref": "b" * 40,
            "message": "",
            "csrf_token": csrf,
        },
    )
    assert r.status_code == 303
    restore_call = [p for op, p in fake_helper.calls if op == "restore_file"][-1]
    assert restore_call["message"].startswith("Restore a.conf from bbbbbbb")


async def test_dirty_tree_error_rendered(
    client: AsyncClient, fake_helper, login
) -> None:
    fake_helper.responses.update(
        {
            "status": {
                "head": None,
                "branch": "main",
                "dirty_paths": ["a.conf"],
                "rollback": None,
                "apt_tag_enabled": True,
            },
            "tree": {"ref": "HEAD", "paths": []},
            "commits": {"commits": [], "has_more": False},
            "edit_file": HelperError(
                "TREE_DIRTY", "Working tree is dirty", {"paths": ["a.conf"]}
            ),
        }
    )
    await login(client)
    csrf = hidden_csrf((await client.get("/")).text)
    r = await client.post(
        "/files/edit",
        data={
            "path": "a.conf",
            "content": "x",
            "message": "m",
            "csrf_token": csrf,
        },
    )
    assert r.status_code == 409 and "a.conf" in r.text
