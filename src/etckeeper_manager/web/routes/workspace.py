"""Workspace read UI routes."""

from __future__ import annotations

import asyncio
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
from etckeeper_manager.web.highlight import highlight_file
from etckeeper_manager.web.tree import (
    RAINBOW_COLOR_COUNT,
    TreeFileEntry,
    TreeNode,
    TreeStatus,
    build_tree,
)

router = APIRouter()

COMMIT_PAGE_SIZE = 100


def _error_status(exc: HelperError) -> int:
    if exc.code in (
        "TREE_DIRTY",
        "ROLLBACK_DEVIATIONS",
        "ROLLBACK_ACTIVE",
    ):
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
    entries: list[TreeFileEntry] = []
    for item in raw_paths:
        if not isinstance(item, dict):
            continue
        path = item.get("path")
        kind = item.get("kind")
        if not (isinstance(path, str) and isinstance(kind, str)):
            continue
        raw_status = item.get("status")
        status: TreeStatus
        if raw_status in (
            "committed",
            "uncommitted",
            "modified",
            "ignored",
            "deleted",
        ):
            status = raw_status
        else:
            status = "committed"
        raw_color = item.get("color_index")
        color_index: int | None = None
        if (
            isinstance(raw_color, int)
            and not isinstance(raw_color, bool)
            and 0 <= raw_color < RAINBOW_COLOR_COUNT
        ):
            color_index = raw_color
        raw_last = item.get("last_commit")
        last_short: str | None = None
        last_at: str | None = None
        if isinstance(raw_last, dict):
            raw_short = raw_last.get("short")
            if isinstance(raw_short, str):
                last_short = raw_short
            raw_at = raw_last.get("committed_at")
            if isinstance(raw_at, str):
                last_at = raw_at
        raw_link = item.get("link_ref")
        link_ref = raw_link if isinstance(raw_link, str) else None
        entries.append(
            TreeFileEntry(
                path=path,
                kind=kind,
                status=status,
                color_index=color_index,
                last_commit_short=last_short,
                last_commit_at=last_at,
                link_ref=link_ref,
            )
        )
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
    force_confirm: bool = False,
    deviation_paths: list[str] | None = None,
) -> Response:
    """Load workspace data through the helper and render the full page."""
    helper = get_helper(request)
    status_data: dict[str, object] | None = None
    tree_data: dict[str, object] | None = None
    commits_data: dict[str, object] | None = None
    repo_commits_data: dict[str, object] | None = None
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
        if path is None:
            repo_commits_data = commits_data
        else:
            repo_commits_data = helper.call(
                "commits",
                {
                    "limit": COMMIT_PAGE_SIZE,
                    "offset": 0,
                    "path": None,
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
    repo_commits, _repo_has_more = _commits_from_payload(repo_commits_data)
    file_view = file_data
    if file_data is not None and file_data.get("kind") == "file":
        raw_path = file_data.get("path")
        raw_content = file_data.get("content")
        if isinstance(raw_path, str) and isinstance(raw_content, str):
            highlighted = await asyncio.to_thread(highlight_file, raw_path, raw_content)
            file_view = {
                **file_data,
                "highlighted": highlighted.html,
                "language": highlighted.language,
                "language_slug": highlighted.language_slug,
            }
    return render_template(
        request,
        "workspace.html",
        {
            "status": status_data or {},
            "tree": tree_data,
            "tree_nodes": tree_nodes,
            "commits": commits,
            "repo_commits": repo_commits,
            "has_more": has_more,
            "file": file_view,
            "selected_path": path,
            "tree_ref": tree_ref,
            "offset": offset,
            "notice": notice,
            "error": error,
            "force_confirm": force_confirm,
            "deviation_paths": deviation_paths or [],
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


@router.post("/history/compact")
@router.post("/compact")
async def compact_history_action(request: Request) -> Response:
    require_admin(request)
    form = await request.form()
    supplied = form.get("csrf_token")
    verify_csrf(request, supplied if isinstance(supplied, str) else None)
    raw_target = form.get("target_ref")
    target_ref = raw_target if isinstance(raw_target, str) else ""
    if not target_ref:
        return await render_workspace(
            request,
            error="A target commit is required.",
            status_code=400,
            load_file=False,
        )
    helper = get_helper(request)
    try:
        result = helper.call("compact", {"target_ref": target_ref})
    except HelperError as exc:
        return await render_workspace(
            request,
            error=_error_message(exc),
            status_code=_error_status(exc),
            load_file=False,
        )
    if result.get("changed"):
        combined_count = result.get("combined_count")
        updated_tags = result.get("updated_tags")
        notice = f"Compacted {combined_count} older commits"
        if isinstance(updated_tags, list) and updated_tags:
            tag_count = len(updated_tags)
            suffix = "tag" if tag_count == 1 else "tags"
            notice += f"; moved {tag_count} {suffix}"
    else:
        combined_count = result.get("combined_count")
        if combined_count == 1:
            notice = "Not enough older commits to compact"
        else:
            notice = "No older commits to compact"
    location = "/?" + urlencode({"notice": notice})
    return RedirectResponse(location, status_code=303)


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


@router.get("/partials/rollback-banner")
async def rollback_banner(request: Request) -> Response:
    require_admin(request)
    helper = get_helper(request)
    status_data: dict[str, object] = {}
    error: str | None = None
    try:
        status_data = helper.call("status", {})
    except HelperError as exc:
        error = _error_message(exc)
    return render_template(
        request,
        "partials/_rollback_banner.html",
        {"status": status_data, "error": error},
    )


@router.post("/rollback/start")
async def rollback_start_action(request: Request) -> Response:
    require_admin(request)
    form = await request.form()
    supplied = form.get("csrf_token")
    verify_csrf(request, supplied if isinstance(supplied, str) else None)
    raw_target = form.get("target_ref")
    target_ref = raw_target if isinstance(raw_target, str) else ""
    raw_scope = form.get("scope")
    scope = raw_scope if isinstance(raw_scope, str) else ""
    raw_timeout = form.get("timeout_minutes")
    timeout_minutes: int | None = None
    if isinstance(raw_timeout, str):
        try:
            timeout_minutes = int(raw_timeout)
        except ValueError:
            timeout_minutes = None
    if (
        not target_ref
        or scope not in ("files", "all")
        or timeout_minutes is None
        or timeout_minutes < 1
        or timeout_minutes > 1440
    ):
        return await render_workspace(
            request,
            error=(
                "Select a target commit, scope, and timeout between 1 and 1440 minutes."
            ),
            status_code=400,
            load_file=False,
        )
    raw_paths = form.getlist("paths")
    selected_paths = [item for item in raw_paths if isinstance(item, str)]
    params: dict[str, object] = {
        "target_ref": target_ref,
        "scope": scope,
        "paths": selected_paths if scope == "files" else None,
        "timeout_seconds": timeout_minutes * 60,
    }
    helper = get_helper(request)
    try:
        helper.call("rollback_start", params)
    except HelperError as exc:
        return await render_workspace(
            request,
            error=_error_message(exc),
            status_code=_error_status(exc),
            load_file=False,
        )
    location = "/?" + urlencode(
        {"notice": (f"Temporary rollback started to {target_ref[:7]}")}
    )
    return RedirectResponse(location, status_code=303)


@router.post("/rollback/end")
async def rollback_end_action(request: Request) -> Response:
    require_admin(request)
    form = await request.form()
    supplied = form.get("csrf_token")
    verify_csrf(request, supplied if isinstance(supplied, str) else None)
    raw_force = form.get("force")
    force = isinstance(raw_force, str) and raw_force.lower() in (
        "true",
        "1",
        "on",
        "yes",
    )
    helper = get_helper(request)
    try:
        result = helper.call("rollback_end", {"force": force})
    except HelperError as exc:
        if exc.code == "ROLLBACK_DEVIATIONS":
            raw_paths = exc.details.get("paths")
            deviation_paths = (
                [str(item) for item in raw_paths] if isinstance(raw_paths, list) else []
            )
            return await render_workspace(
                request,
                error=_error_message(exc),
                status_code=409,
                force_confirm=True,
                deviation_paths=deviation_paths,
                load_file=False,
            )
        return await render_workspace(
            request,
            error=_error_message(exc),
            status_code=_error_status(exc),
            load_file=False,
        )
    notice = "Temporary rollback ended"
    backup_path = result.get("backup_path")
    if isinstance(backup_path, str) and backup_path:
        notice = f"{notice}; backup saved to {backup_path}"
    location = "/?" + urlencode({"notice": notice})
    return RedirectResponse(location, status_code=303)
