from httpx import AsyncClient

from etckeeper_manager.helper.errors import HelperError
from tests.support import hidden_csrf

STATUS = {
    "head": {
        "sha": "a" * 40,
        "short": "aaaaaaa",
        "subject": "latest",
        "author_name": "A",
        "author_email": "a@b",
        "committed_at": "2026-12-16T00:00:00+00:00",
        "tags": [],
    },
    "branch": "main",
    "dirty_paths": [],
    "rollback": None,
    "apt_tag_enabled": True,
}
TREE = {"ref": "a" * 40, "paths": []}
COMMITS = {
    "commits": [
        {
            "sha": "a" * 40,
            "short": "aaaaaaa",
            "author_name": "A",
            "author_email": "a@b",
            "authored_at": "2026-12-16T00:00:00+00:00",
            "committed_at": "2026-12-16T00:00:00+00:00",
            "subject": "latest",
            "body": "",
            "tags": [],
        },
        {
            "sha": "b" * 40,
            "short": "bbbbbbb",
            "author_name": "A",
            "author_email": "a@b",
            "authored_at": "2026-12-15T00:00:00+00:00",
            "committed_at": "2026-12-15T00:00:00+00:00",
            "subject": "older",
            "body": "",
            "tags": [],
        },
    ],
    "has_more": False,
}


async def test_compact_form_and_success(
    client: AsyncClient, fake_helper, login
) -> None:
    fake_helper.responses.update(
        {
            "status": STATUS,
            "tree": TREE,
            "commits": COMMITS,
            "compact": {
                "changed": True,
                "combined_count": 4,
                "rewritten_count": 2,
                "branch": "main",
                "old_head": "a" * 40,
                "new_head": "c" * 40,
                "combined_sha": "d" * 40,
                "updated_tags": [],
            },
        }
    )
    await login(client)
    page = await client.get("/")
    assert page.status_code == 200
    assert 'action="/history/compact"' in page.text
    assert 'id="compact-target"' in page.text
    assert "All commits older than the selected commit" in page.text
    assert 'class="top-actions"' in page.text
    assert (
        page.text.index('class="pane rollback-pane"')
        < page.text.index('id="compact-form"')
        < page.text.index('class="workspace-grid"')
    )
    csrf = hidden_csrf(page.text)
    response = await client.post(
        "/history/compact",
        data={"target_ref": "a" * 40, "csrf_token": csrf},
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/?notice=Compacted+4+older+commits"
    assert [p for op, p in fake_helper.calls if op == "compact"] == [
        {"target_ref": "a" * 40}
    ]
    alias = await client.post(
        "/compact",
        data={"target_ref": "a" * 40, "csrf_token": csrf},
    )
    assert alias.status_code == 303


async def test_compact_noop_and_error_handling(
    client: AsyncClient, fake_helper, login
) -> None:
    fake_helper.responses.update(
        {
            "status": STATUS,
            "tree": TREE,
            "commits": COMMITS,
            "compact": {
                "changed": False,
                "combined_count": 1,
                "rewritten_count": 0,
                "branch": "main",
                "old_head": "a" * 40,
                "new_head": "a" * 40,
                "combined_sha": None,
                "updated_tags": [],
            },
        }
    )
    await login(client)
    page = await client.get("/")
    csrf = hidden_csrf(page.text)
    response = await client.post(
        "/history/compact",
        data={"target_ref": "a" * 40, "csrf_token": csrf},
    )
    assert response.status_code == 303
    assert (
        response.headers["location"] == "/?notice=Not+enough+older+commits+to+compact"
    )

    fake_helper.responses["compact"] = HelperError(
        "TREE_DIRTY", "Working tree is not clean"
    )
    response = await client.post(
        "/history/compact",
        data={"target_ref": "a" * 40, "csrf_token": csrf},
    )
    assert response.status_code == 409
    assert "Working tree is not clean" in response.text

    response = await client.post("/history/compact", data={"csrf_token": csrf})
    assert response.status_code == 400
    assert "A target commit is required" in response.text


async def test_compact_requires_csrf_and_login(
    client: AsyncClient, fake_helper, login
) -> None:
    response = await client.post(
        "/history/compact",
        data={"target_ref": "a" * 40},
        headers={"HX-Request": "true"},
    )
    assert response.status_code == 401
    assert response.headers["hx-redirect"] == "/login"
    await login(client)
    fake_helper.responses.update({"status": STATUS, "tree": TREE, "commits": COMMITS})
    response = await client.post("/history/compact", data={"target_ref": "a" * 40})
    assert response.status_code == 403
    assert response.headers.get("hx-redirect") is None


async def test_compact_targets_entire_repository_when_file_selected(
    client: AsyncClient, fake_helper, login
) -> None:
    repo_commit = {
        **COMMITS["commits"][0],
        "sha": "c" * 40,
        "short": "ccccccc",
        "subject": "repo-wide commit",
    }
    file_commit = {
        **COMMITS["commits"][0],
        "sha": "d" * 40,
        "short": "ddddddd",
        "subject": "file-only commit",
    }

    def commits(params):
        if params.get("path") is None:
            return {"commits": [repo_commit], "has_more": False}
        return {"commits": [file_commit], "has_more": False}

    fake_helper.responses.update(
        {
            "status": STATUS,
            "tree": TREE,
            "commits": commits,
            "file_content": {
                "path": "ssh/sshd_config",
                "ref": "a" * 40,
                "kind": "file",
                "content": "Port 22\n",
                "size": 8,
                "mode": "100644",
                "editable": True,
                "truncated": False,
            },
        }
    )
    await login(client)
    page = await client.get("/", params={"path": "ssh/sshd_config"})
    assert page.status_code == 200
    assert (
        "commits",
        {"limit": 100, "offset": 0, "path": "ssh/sshd_config"},
    ) in fake_helper.calls
    assert (
        "commits",
        {"limit": 100, "offset": 0, "path": None},
    ) in fake_helper.calls

    compact_start = page.text.index('id="compact-target"')
    compact_end = page.text.index("</select>", compact_start)
    compact_options = page.text[compact_start:compact_end]
    assert "repo-wide commit" in compact_options
    assert "file-only commit" not in compact_options

    rollback_start = page.text.index('id="rollback-target"')
    rollback_end = page.text.index("</select>", rollback_start)
    rollback_options = page.text[rollback_start:rollback_end]
    assert "repo-wide commit" in rollback_options
    assert "file-only commit" not in rollback_options
