"""AST helpers for bounded JavaScript framework observations."""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Sequence
from itertools import accumulate
from pathlib import PurePosixPath
from typing import Protocol

from fetchcore.repository.extractors.languages.tree_sitter import _parser
from fetchcore.repository.indexing import KnowledgeDocument
from fetchcore.repository.safe_scan import SafeSource

class Node(Protocol):
    """Subset of a grammar node used by the JavaScript interpreters."""

    @property
    def type(self) -> str: ...

    @property
    def start_byte(self) -> int: ...

    @property
    def end_byte(self) -> int: ...

    @property
    def has_error(self) -> bool: ...

    @property
    def children(self) -> Sequence[Node]: ...

    @property
    def named_children(self) -> Sequence[Node]: ...

    def child_by_field_name(self, name: str) -> Node | None: ...


class _Tree(Protocol):
    @property
    def root_node(self) -> Node: ...


class JavascriptSyntax:
    """Keep the parser tree and its immutable source buffer together."""

    def __init__(self, source: SafeSource) -> None:
        suffix = PurePosixPath(source.relative).suffix
        language = ("typescript" if suffix in {".ts", ".mts", ".cts"} else
                    "tsx" if suffix == ".tsx" else "javascript")
        self.data = source.content.encode()
        self.line_ends = tuple(accumulate(
            len(line.encode()) for line in source.content.splitlines(keepends=True)
        ))
        self.tree: _Tree = _parser(language).parse(self.data)

    def line(self, offset: int) -> int:
        return bisect_right(self.line_ends, offset) + 1

    def text(self, node: Node | None) -> str:
        return self.data[node.start_byte:node.end_byte].decode() if node is not None else ""

    def literal(self, node: Node | None) -> str | None:
        if node is None or node.type != "string" or len(node.named_children) != 1:
            return None
        fragment, = node.named_children
        return self.text(fragment) if fragment.type == "string_fragment" else None

    def member(self, node: Node | None) -> tuple[str, str] | None:
        if node is None or node.type != "member_expression":
            return None
        receiver = node.child_by_field_name("object")
        prop = node.child_by_field_name("property")
        if receiver is None or receiver.type != "identifier" or prop is None:
            return None
        return self.text(receiver), self.text(prop)


def smallest_covering_chunk(
    chunks: list[KnowledgeDocument], start: int, end: int,
) -> KnowledgeDocument | None:
    return min(
        (doc for doc in chunks if doc.line_start <= start <= end <= doc.line_end),
        key=lambda doc: (doc.line_end - doc.line_start, doc.line_start, doc.id),
        default=None,
    )
