"""Workspace read UI routes."""

from __future__ import annotations

from fastapi import APIRouter, Request
from starlette.responses import Response

from etckeeper_manager.helper.errors import HelperError
from etckeeper_manager.web.deps import (
    get_helper,
    render_template,
    require_admin,
)
from etckeeper_manager.web.tree import TreeNode, build_tree

router = APIRouter()

COMMIT_PAGE_SIZE = 100


def _error_status(exc: HelperError) -> int:
    if exc.code in ("TREE_DIRTY", "ROLLBACK_DEVIATIONS"):
        return 409
    return 400


def _error_message(exc: HelperError) -> str:
    raw_paths = exc.details.get("paths")
    if isinstance(raw_paths, list) and raw_paths:
        joined = ", ".join(str(item) for item in raw_paths)
        return f"{exc.message}: {joined}"
    return exc.message


def _tree_nodes_from_payload(
    tree_data: dict[str, object] | None,
) -> list[TreeNode]:
    if tree_data is None:
        return []
    raw_paths = tree_data.get("paths")
    if not isinstance(raw_paths, list):
        return []
    entries: list[tuple[str, str]] = []
    for item in raw_paths:
        if not isinstance(item, dict):
            continue
        path = item.get("path")
        kind = item.get("kind")
        if isinstance(path, str) and isinstance(kind, str):
            entries.append((path, kind))
    return build_tree(entries)


def _commits_from_payload(
    commits_data: dict[str, object] | None,
) -> tuple[list[dict[str, object]], bool]:
    if commits_data is None:
        return [], False
    raw_commits = commits_data.get("commits")
    commits: list[dict[str, object]] = []
    if isinstance(raw_commits, list):
        for item in raw_commits:
            if isinstance(item, dict):
                commits.append(item)
    return commits, bool(commits_data.get("has_more"))


async def render_workspace(
    request: Request,
    *,
    path: str | None = None,
    tree_ref: str = "HEAD",
    offset: int = 0,
    notice: str | None = None,
    error: str | None = None,
    status_code: int = 200,
) -> Response:
    """Load workspace data through the helper and render the full page."""
    helper = get_helper(request)
    status_data: dict[str, object] | None = None
    tree_data: dict[str, object] | None = None
    commits_data: dict[str, object] | None = None
    file_data: dict[str, object] | None = None
    try:
        status_data = helper.call("status", {})
        tree_data = helper.call("tree", {"ref": tree_ref})
        commits_data = helper.call(
            "commits",
            {
                "limit": COMMIT_PAGE_SIZE,
                "offset": offset,
                "path": path,
            },
        )
        if path is not None:
            file_data = helper.call("file_content", {"path": path, "ref": tree_ref})
    except HelperError as exc:
        if error is None:
            error = _error_message(exc)
            status_code = _error_status(exc)
    tree_nodes = _tree_nodes_from_payload(tree_data)
    commits, has_more = _commits_from_payload(commits_data)
    return render_template(
        request,
        "workspace.html",
        {
            "status": status_data or {},
            "tree": tree_data,
            "tree_nodes": tree_nodes,
            "commits": commits,
            "has_more": has_more,
            "file": file_data,
            "selected_path": path,
            "tree_ref": tree_ref,
            "offset": offset,
            "notice": notice,
            "error": error,
        },
        status_code=status_code,
    )


@router.get("/")
async def workspace_home(
    request: Request,
    path: str | None = None,
    tree_ref: str = "HEAD",
    offset: int = 0,
    notice: str | None = None,
) -> Response:
    require_admin(request)
    return await render_workspace(
        request,
        path=path,
        tree_ref=tree_ref,
        offset=offset,
        notice=notice,
    )
