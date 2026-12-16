"""Workspace read UI routes."""

from __future__ import annotations

from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Query, Request
from fastapi.responses import RedirectResponse
from starlette.responses import Response

from etckeeper_manager.helper.errors import HelperError
from etckeeper_manager.web.deps import (
    get_helper,
    render_template,
    require_admin,
    verify_csrf,
)
from etckeeper_manager.web.diff import parse_unified_diff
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
    load_file: bool = True,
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
        if path is not None and load_file:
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


@router.post("/files/edit")
async def edit_file_action(request: Request) -> Response:
    require_admin(request)
    form = await request.form()
    supplied = form.get("csrf_token")
    verify_csrf(request, supplied if isinstance(supplied, str) else None)
    raw_path = form.get("path")
    raw_content = form.get("content")
    raw_message = form.get("message")
    path = raw_path if isinstance(raw_path, str) else ""
    content = raw_content if isinstance(raw_content, str) else ""
    message = (
        raw_message.strip()
        if isinstance(raw_message, str) and raw_message.strip()
        else f"Edit {path} via etckeeper-manager"
    )
    if not path or not isinstance(raw_content, str):
        return await render_workspace(
            request,
            path=path or None,
            error="Path and content are required.",
            status_code=400,
            load_file=False,
        )
    helper = get_helper(request)
    try:
        helper.call(
            "edit_file",
            {"path": path, "content": content, "message": message},
        )
    except HelperError as exc:
        return await render_workspace(
            request,
            path=path or None,
            error=_error_message(exc),
            status_code=409 if exc.code == "TREE_DIRTY" else 400,
            load_file=False,
        )
    location = "/?" + urlencode({"path": path, "notice": f"Edited {path}"})
    return RedirectResponse(location, status_code=303)


@router.post("/files/restore")
async def restore_file_action(request: Request) -> Response:
    require_admin(request)
    form = await request.form()
    supplied = form.get("csrf_token")
    verify_csrf(request, supplied if isinstance(supplied, str) else None)
    raw_path = form.get("path")
    raw_source = form.get("source_ref")
    raw_message = form.get("message")
    path = raw_path if isinstance(raw_path, str) else ""
    source_ref = raw_source if isinstance(raw_source, str) else ""
    default_message = f"Restore {path} from {source_ref[:7]} via etckeeper-manager"
    message = (
        raw_message.strip()
        if isinstance(raw_message, str) and raw_message.strip()
        else default_message
    )
    if not path or not source_ref:
        return await render_workspace(
            request,
            path=path or None,
            error="Path and source_ref are required.",
            status_code=400,
            load_file=False,
        )
    helper = get_helper(request)
    try:
        helper.call(
            "restore_file",
            {
                "path": path,
                "source_ref": source_ref,
                "message": message,
            },
        )
    except HelperError as exc:
        return await render_workspace(
            request,
            path=path or None,
            error=_error_message(exc),
            status_code=409 if exc.code == "TREE_DIRTY" else 400,
            load_file=False,
        )
    location = "/?" + urlencode({"path": path, "notice": f"Restored {path}"})
    return RedirectResponse(location, status_code=303)


def _diff_sections_from_payload(
    comparison: dict[str, object],
) -> list[dict[str, object]]:
    raw_sections = comparison.get("sections")
    if not isinstance(raw_sections, list):
        return []
    sections: list[dict[str, object]] = []
    step_number = 0
    for item in raw_sections:
        if not isinstance(item, dict):
            continue
        raw_kind = item.get("kind")
        kind = raw_kind if isinstance(raw_kind, str) else "step"
        if kind == "combined":
            label = "Combined diff"
        else:
            step_number += 1
            kind = "step"
            label = f"Step {step_number}"
        raw_from = item.get("from_ref")
        from_ref = raw_from if isinstance(raw_from, str) else ""
        raw_to = item.get("to_ref")
        to_ref = raw_to if isinstance(raw_to, str) else ""
        raw_patch = item.get("patch")
        patch = raw_patch if isinstance(raw_patch, str) else ""
        sections.append(
            {
                "kind": kind,
                "label": label,
                "from_ref": from_ref,
                "to_ref": to_ref,
                "from_short": from_ref[:7],
                "to_short": to_ref[:7],
                "patch": patch,
                "parsed": parse_unified_diff(patch),
                "truncated": bool(item.get("truncated")),
            }
        )
    return sections


@router.get("/diff")
async def diff_view(
    request: Request,
    commits: Annotated[list[str], Query(default_factory=list)],
    path: str | None = None,
) -> Response:
    require_admin(request)
    if path is None or len(commits) < 2:
        return render_template(
            request,
            "partials/_diff.html",
            {
                "sections": [],
                "error": "Select a file and at least two commits.",
            },
            status_code=400,
        )
    helper = get_helper(request)
    try:
        comparison = helper.call("compare", {"path": path, "commits": commits})
    except HelperError as exc:
        return render_template(
            request,
            "partials/_diff.html",
            {"sections": [], "error": _error_message(exc)},
            status_code=_error_status(exc),
        )
    sections = _diff_sections_from_payload(comparison)
    return render_template(
        request,
        "partials/_diff.html",
        {"sections": sections, "error": None},
        status_code=200,
    )
