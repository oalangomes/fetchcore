"""AST helpers for bounded JavaScript framework observations."""

from __future__ import annotations

from bisect import bisect_right
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from fetchcore.repository.extractors.languages.tree_sitter import _parser
from fetchcore.repository.indexing import KnowledgeDocument
from fetchcore.repository.safe_scan import SafeSource

if TYPE_CHECKING:
    from tree_sitter import Node as _Node  # type: ignore[import-not-found,unused-ignore]
    from tree_sitter import Tree  # type: ignore[import-not-found,unused-ignore]

    Node = _Node


class JavascriptSyntax:
    """Keep the parser tree and its immutable source buffer together."""

    def __init__(self, source: SafeSource) -> None:
        suffix = PurePosixPath(source.relative).suffix
        language = ("typescript" if suffix in {".ts", ".mts", ".cts"} else
                    "tsx" if suffix == ".tsx" else "javascript")
        self.data = source.content.encode()
        self.newlines = tuple(index for index, byte in enumerate(self.data) if byte == 10)
        self.tree: Tree = _parser(language).parse(self.data)

    def line(self, offset: int) -> int:
        return bisect_right(self.newlines, offset - 1) + 1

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
