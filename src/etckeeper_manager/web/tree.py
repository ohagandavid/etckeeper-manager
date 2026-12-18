"""Nested tree builder for the /etc file list."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

NodeKind = Literal["dir", "file", "symlink"]
TreeStatus = Literal["committed", "uncommitted", "modified", "ignored", "deleted"]
RAINBOW_COLOR_COUNT = 7


@dataclass(frozen=True)
class TreeFileEntry:
    path: str
    kind: str
    status: TreeStatus = "committed"
    color_index: int | None = None
    last_commit_short: str | None = None
    last_commit_at: str | None = None
    link_ref: str | None = None


@dataclass(frozen=True)
class TreeNode:
    name: str
    path: str
    kind: NodeKind
    children: tuple[TreeNode, ...] = ()
    status: TreeStatus = "committed"
    color_index: int | None = None
    last_commit_short: str | None = None
    last_commit_at: str | None = None
    link_ref: str | None = None


@dataclass
class _NodeBuilder:
    name: str
    path: str
    kind: NodeKind | None = None
    children: dict[str, _NodeBuilder] = field(default_factory=dict)
    status: TreeStatus = "committed"
    color_index: int | None = None
    last_commit_short: str | None = None
    last_commit_at: str | None = None
    link_ref: str | None = None


def _convert(builder: _NodeBuilder) -> TreeNode:
    children = [_convert(child) for child in builder.children.values()]
    children.sort(key=lambda node: (0 if node.kind == "dir" else 1, node.name))
    kind: NodeKind
    if builder.kind is not None:
        kind = builder.kind
    else:
        kind = "dir"
    return TreeNode(
        name=builder.name,
        path=builder.path,
        kind=kind,
        children=tuple(children),
        status=builder.status,
        color_index=builder.color_index,
        last_commit_short=builder.last_commit_short,
        last_commit_at=builder.last_commit_at,
        link_ref=builder.link_ref,
    )


def build_tree(entries: Sequence[tuple[str, str] | TreeFileEntry]) -> list[TreeNode]:
    """Build a nested sorted tree from path/kind entries."""
    roots: dict[str, _NodeBuilder] = {}
    for raw_entry in entries:
        if isinstance(raw_entry, TreeFileEntry):
            entry = raw_entry
        else:
            raw_path, raw_kind = raw_entry
            entry = TreeFileEntry(path=raw_path, kind=raw_kind)
        segments = [segment for segment in entry.path.split("/") if segment]
        if not segments:
            continue
        current_children = roots
        prefix: list[str] = []
        node: _NodeBuilder | None = None
        for segment in segments:
            prefix.append(segment)
            node = current_children.get(segment)
            if node is None:
                node = _NodeBuilder(name=segment, path="/".join(prefix))
                current_children[segment] = node
            current_children = node.children
        assert node is not None
        node.kind = "symlink" if entry.kind == "symlink" else "file"
        node.status = entry.status
        node.color_index = entry.color_index
        node.last_commit_short = entry.last_commit_short
        node.last_commit_at = entry.last_commit_at
        node.link_ref = entry.link_ref
    roots_list = [_convert(builder) for builder in roots.values()]
    roots_list.sort(key=lambda node: (0 if node.kind == "dir" else 1, node.name))
    return roots_list
