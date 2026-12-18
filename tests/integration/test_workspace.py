from html.parser import HTMLParser
from pathlib import Path

from httpx import AsyncClient

ROOT = Path(__file__).resolve().parents[2]


class _HierarchyParser(HTMLParser):
    VOID_TAGS = {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
    LAYOUT_CLASSES = {
        "workspace-grid",
        "tree-pane",
        "file-pane",
        "history-column",
        "commits-pane",
    }

    def __init__(self) -> None:
        super().__init__()
        self.stack: list[tuple[str, list[str]]] = []
        self.parents: dict[str, list[str]] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key: value or "" for key, value in attrs}
        classes = values.get("class", "").split()
        ident = values.get("id", "")
        markers = [name for name in classes if name in self.LAYOUT_CLASSES]
        if ident in {"compare-form", "diff-pane"}:
            markers.append(ident)
        ancestors = [name for _, names in self.stack for name in names]
        for marker in markers:
            self.parents[marker] = ancestors
        if tag not in self.VOID_TAGS:
            self.stack.append((tag, classes))

    def handle_endtag(self, tag: str) -> None:
        if tag in self.VOID_TAGS:
            return
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break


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
    assert 'class="rollback-target-field"' in r.text
    assert 'class="rollback-target-select"' in r.text
    style = (
        ROOT / "src" / "etckeeper_manager" / "web" / "static" / "style.css"
    ).read_text()
    target_block = style.split(".rollback-target-select {", 1)[1].split("}", 1)[0]
    assert "text-overflow: ellipsis" in target_block
    assert "max-width: 100%" in target_block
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


async def test_workspace_tree_filter_and_right_history_column(
    client: AsyncClient, fake_helper, login
) -> None:
    tree = {
        "ref": TREE["ref"],
        "paths": [
            {
                **TREE["paths"][0],
                "last_commit": {
                    "short": "bbbbbbb",
                    "committed_at": "2026-12-16T00:00:00+00:00",
                },
            },
            TREE["paths"][1],
            {
                "path": "new.conf",
                "mode": "100644",
                "kind": "file",
                "status": "modified",
            },
        ],
    }
    fake_helper.responses.update(
        {
            "status": STATUS,
            "tree": tree,
            "commits": {"commits": [COMMIT], "has_more": False},
            "file_content": FILE,
        }
    )
    await login(client)
    r = await client.get("/")
    assert r.status_code == 200
    assert 'id="tree-filter"' in r.text
    assert 'data-path="ssh/sshd_config"' in r.text
    assert 'class="history-column"' in r.text
    assert '<ul class="tree-legend"' in r.text
    assert "Modified in working tree:" in r.text
    assert "Last commit bbbbbbb on 2026-12-16T00:00:00+00:00" in r.text
    assert (
        r.text.index('class="pane tree-pane"')
        < r.text.index('class="pane file-pane"')
        < r.text.index('class="history-column"')
        < r.text.index('class="pane commits-pane"')
        < r.text.index('id="compare-form"')
        < r.text.index('id="diff-pane"')
    )
    parser = _HierarchyParser()
    parser.feed(r.text)
    assert "workspace-grid" in parser.parents["history-column"]
    assert "history-column" not in parser.parents["file-pane"]
    for marker in ("commits-pane", "compare-form", "diff-pane"):
        assert "history-column" in parser.parents[marker]
    style = (
        ROOT / "src" / "etckeeper_manager" / "web" / "static" / "style.css"
    ).read_text()
    grid_block = style.split(".workspace-grid {", 1)[1].split("}", 1)[0]
    assert grid_block.count("minmax(") == 3


async def test_file_view_renders_syntax_highlighting_safely(
    client: AsyncClient, fake_helper, login
) -> None:
    fake_helper.responses.update(
        {
            "status": STATUS,
            "tree": TREE,
            "commits": {"commits": [COMMIT], "has_more": False},
            "file_content": {
                **FILE,
                "path": "python/app.py",
                "content": "def f():\n    return '<script>'\n",
            },
        }
    )
    await login(client)
    r = await client.get("/", params={"path": "python/app.py"})
    assert r.status_code == 200
    assert 'class="file-lang lang-python"' in r.text
    assert 'class="k"' in r.text
    assert "&lt;script&gt;" in r.text and "<script>" not in r.text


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
    assert "Deleted recently" not in r.text and "Not committed" not in r.text


async def test_tree_renders_colors_deleted_and_uncommitted_statuses(
    client: AsyncClient, fake_helper, login
) -> None:
    old = "b" * 40
    fake_helper.responses.update(
        {
            "status": STATUS,
            "tree": {
                "ref": "a" * 40,
                "paths": [
                    {
                        "path": "tracked.conf",
                        "kind": "file",
                        "mode": "100644",
                        "status": "committed",
                        "color_index": 2,
                        "last_commit": {
                            "sha": "c" * 40,
                            "short": "ccccccc",
                            "committed_at": "2026-12-15T00:00:00+00:00",
                        },
                    },
                    {
                        "path": "gone.conf",
                        "kind": "file",
                        "mode": "100644",
                        "status": "deleted",
                        "link_ref": old,
                    },
                    {
                        "path": "fresh.conf",
                        "kind": "file",
                        "mode": "100644",
                        "status": "uncommitted",
                    },
                    {
                        "path": "modified.conf",
                        "kind": "file",
                        "mode": "100644",
                        "status": "modified",
                    },
                    {
                        "path": "ignored.conf",
                        "kind": "file",
                        "mode": "100644",
                        "status": "ignored",
                    },
                ],
            },
            "commits": {"commits": [COMMIT], "has_more": False},
            "file_content": FILE,
        }
    )
    await login(client)
    r = await client.get("/")
    assert r.status_code == 200
    assert "tree-color-2" in r.text
    assert "status-deleted" in r.text
    assert "status-uncommitted" in r.text
    assert "status-modified" in r.text
    assert "status-ignored" in r.text
    assert "Deleted recently" in r.text and "Not committed" in r.text
    assert "Modified" in r.text and "Ignored by etckeeper" in r.text
    assert 'name="paths" value="tracked.conf"' in r.text
    assert 'name="paths" value="gone.conf"' in r.text
    assert 'name="paths" value="modified.conf"' in r.text
    assert 'name="paths" value="fresh.conf"' not in r.text
    assert 'name="paths" value="ignored.conf"' not in r.text
    assert f"tree_ref={old}" in r.text
