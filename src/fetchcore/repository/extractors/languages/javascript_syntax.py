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

    def utf16_column(self, offset: int) -> int:
        line = self.line(offset)
        start = self.line_ends[line - 2] if line > 1 else 0
        return len(self.data[start:offset].decode().encode("utf-16-le")) // 2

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

    def changed_bindings(self, configuration_methods: frozenset[str] = frozenset()) -> set[str]:
        """Conservatively collect local writes and framework mutators through const aliases."""
        nodes = [self.tree.root_node]
        changed: set[str] = set()
        aliases: dict[str, set[str]] = {}
        while nodes:
            node = nodes.pop()
            nodes.extend(node.named_children)
            target = None
            if node.type in {"assignment_expression", "augmented_assignment_expression"}:
                target = node.child_by_field_name("left")
            elif node.type == "update_expression" or (
                node.type == "unary_expression" and node.children[0].type == "delete"
            ):
                target = node.child_by_field_name("argument")
            elif node.type == "call_expression":
                member = self.member(node.child_by_field_name("function"))
                if member and member[1] in configuration_methods:
                    changed.add(member[0])
                if member in {
                    ("Object", "assign"), ("Object", "defineProperty"), ("Object", "defineProperties"),
                    ("Object", "setPrototypeOf"), ("Reflect", "set"), ("Reflect", "defineProperty"),
                    ("Reflect", "deleteProperty"), ("Reflect", "setPrototypeOf"),
                }:
                    args = node.child_by_field_name("arguments")
                    if args is not None:
                        target = next((item for item in args.named_children if item.type != "comment"), None)
            elif node.type == "lexical_declaration" and node.children[0].type == "const":
                for entry in node.named_children:
                    name = entry.child_by_field_name("name")
                    value = entry.child_by_field_name("value")
                    if (name is not None and name.type == "identifier"
                            and value is not None and value.type == "identifier"):
                        aliases.setdefault(self.text(name), set()).add(self.text(value))
            while target is not None and target.type in {"member_expression", "subscript_expression"}:
                target = target.child_by_field_name("object")
            if target is not None and target.type == "identifier":
                changed.add(self.text(target))
        stack = list(changed)
        while stack:
            for original in aliases.get(stack.pop(), ()):
                if original not in changed:
                    changed.add(original)
                    stack.append(original)
        return changed


def smallest_covering_chunk(
    chunks: list[KnowledgeDocument], start: int, end: int,
) -> KnowledgeDocument | None:
    return min(
        (doc for doc in chunks if doc.line_start <= start <= end <= doc.line_end),
        key=lambda doc: (doc.line_end - doc.line_start, doc.line_start, doc.id),
        default=None,
    )
