"""Nested tree builder for the tracked /etc file list."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

NodeKind = Literal["dir", "file", "symlink"]


@dataclass(frozen=True)
class TreeNode:
    name: str
    path: str
    kind: NodeKind
    children: tuple[TreeNode, ...] = ()


@dataclass
class _NodeBuilder:
    name: str
    path: str
    kind: NodeKind | None = None
    children: dict[str, _NodeBuilder] = field(default_factory=dict)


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
    )


def build_tree(entries: Sequence[tuple[str, str]]) -> list[TreeNode]:
    """Build a nested sorted tree from (path, kind) entries."""
    roots: dict[str, _NodeBuilder] = {}
    for path, raw_kind in entries:
        segments = [segment for segment in path.split("/") if segment]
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
        node.kind = "symlink" if raw_kind == "symlink" else "file"
    roots_list = [_convert(builder) for builder in roots.values()]
    roots_list.sort(key=lambda node: (0 if node.kind == "dir" else 1, node.name))
    return roots_list
