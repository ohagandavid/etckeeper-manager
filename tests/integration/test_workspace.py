from httpx import AsyncClient

STATUS = {
    "head": {
        "sha": "a" * 40,
        "short": "aaaaaaa",
        "subject": "init",
        "author_name": "A",
        "author_email": "a@b",
        "committed_at": "2026-12-16T00:00:00+00:00",
        "tags": ["apt-20261216-021500"],
    },
    "branch": "main",
    "dirty_paths": [],
    "rollback": None,
    "apt_tag_enabled": True,
}
TREE = {
    "ref": "a" * 40,
    "paths": [
        {"path": "ssh/sshd_config", "mode": "100644", "kind": "file"},
        {"path": "old.conf", "mode": "100644", "kind": "file"},
    ],
}
COMMIT = {
    "sha": "a" * 40,
    "short": "aaaaaaa",
    "author_name": "A",
    "author_email": "a@b",
    "authored_at": "2026-12-16T00:00:00+00:00",
    "committed_at": "2026-12-16T00:00:00+00:00",
    "subject": "init",
    "body": "",
    "tags": ["apt-20261216-021500"],
}
FILE = {
    "path": "ssh/sshd_config",
    "ref": "a" * 40,
    "kind": "file",
    "content": "Port 22\n",
    "size": 8,
    "mode": "100644",
    "editable": True,
    "truncated": False,
}


async def test_workspace_renders_tree_commits_and_file(
    client: AsyncClient, fake_helper, login
) -> None:
    fake_helper.responses.update(
        {
            "status": STATUS,
            "tree": TREE,
            "commits": {"commits": [COMMIT], "has_more": False},
            "file_content": FILE,
        }
    )
    await login(client)
    r = await client.get("/")
    assert r.status_code == 200 and "ssh/sshd_config" in r.text
    assert "apt-20261216-021500" in r.text and 'name="paths"' in r.text
    assert '<details class="tree-dir">' in r.text
    assert "<details open" not in r.text
    assert (
        r.text.index('class="pane tree-pane"')
        < r.text.index('class="pane file-pane"')
        < r.text.index('class="pane commits-pane"')
    )
    r = await client.get("/", params={"path": "ssh/sshd_config"})
    assert r.status_code == 200 and "Port 22" in r.text
    assert (
        "commits",
        {"limit": 100, "offset": 0, "path": "ssh/sshd_config"},
    ) in fake_helper.calls
    assert 'action="/files/edit"' in r.text and 'action="/files/restore"' in r.text


async def test_deleted_file_browsable_at_old_commit(
    client: AsyncClient, fake_helper, login
) -> None:
    old = "b" * 40
    fake_helper.responses.update(
        {
            "status": STATUS,
            "tree": TREE,
            "commits": {"commits": [COMMIT], "has_more": False},
            "file_content": {
                **FILE,
                "path": "old.conf",
                "ref": old,
                "content": "old\n",
            },
        }
    )
    await login(client)
    r = await client.get("/", params={"path": "old.conf", "tree_ref": old})
    assert r.status_code == 200 and "old.conf" in r.text and "old\n" in r.text
    assert ("tree", {"ref": old}) in fake_helper.calls
