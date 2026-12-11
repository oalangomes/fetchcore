"""AST-proven direct calls to same-module Python declarations."""

from __future__ import annotations

import ast
import symtable
from collections import Counter
from collections.abc import Iterator

from fetchcore.repository.calls import CallEvidence


_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_SCOPES = (*_FUNCTIONS, ast.ClassDef, ast.Lambda, ast.ListComp, ast.SetComp,
           ast.DictComp, ast.GeneratorExp)


def _scope_nodes(statements: list[ast.stmt]) -> Iterator[ast.AST]:
    """Visit statements in this scope, excluding nested executable scopes."""
    pending: list[ast.AST] = list(reversed(statements))
    while pending:
        node = pending.pop()
        yield node
        if not isinstance(node, _SCOPES):
            pending.extend(reversed(tuple(ast.iter_child_nodes(node))))


def _module_writes(tree: ast.Module) -> Counter[str]:
    writes: Counter[str] = Counter()
    for node in _scope_nodes(tree.body):
        if isinstance(node, (*_FUNCTIONS, ast.ClassDef)):
            writes[node.name] += 1
            # Definition headers execute in the enclosing scope.
            body = set(node.body)
            headers = (child for child in ast.iter_child_nodes(node) if child not in body)
            writes.update(child.id for header in headers for child in ast.walk(header)
                          if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store))
        elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            writes[node.id] += 1
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            writes.update(alias.asname or alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name:
            writes[node.name] += 1
        elif isinstance(node, ast.MatchMapping) and node.rest:
            writes[node.rest] += 1
    # Global writes can be triggered by another callable. Comprehension walruses
    # can also bind outside their scope. Conservatively exclude both.
    for node in ast.walk(tree):
        if isinstance(node, ast.Global):
            writes.update(node.names)
        elif isinstance(node, ast.NamedExpr) and isinstance(node.target, ast.Name):
            writes[node.target.id] += 1
    return writes


def extract_python_local_calls(
    tree: ast.Module, content: str, module: str | None,
) -> tuple[CallEvidence, ...]:
    targets = {node.name: node for node in tree.body if isinstance(node, _FUNCTIONS)}
    if not targets:
        return ()
    try:
        table = symtable.symtable(content, "<source>", "exec")
    except (SyntaxError, ValueError):
        return ()

    writes = _module_writes(tree)
    results: list[CallEvidence] = []
    for node in tree.body:
        if isinstance(node, _FUNCTIONS):
            results.extend(_function_calls(node, table, module, targets, writes))
        elif isinstance(node, ast.ClassDef):
            scope = _child_scope(table, node)
            if scope is not None:
                owner = ".".join(filter(None, (module, node.name)))
                for member in node.body:
                    if isinstance(member, _FUNCTIONS):
                        results.extend(_function_calls(member, scope, owner, targets, writes))
    return tuple(results)


def _child_scope(
    table: symtable.SymbolTable, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef,
) -> symtable.SymbolTable | None:
    matching = [child for child in table.get_children()
                if child.get_name() == node.name and child.get_lineno() == node.lineno]
    return matching[0] if len(matching) == 1 else None


def _function_calls(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    parent: symtable.SymbolTable,
    owner: str | None,
    targets: dict[str, ast.FunctionDef | ast.AsyncFunctionDef],
    writes: Counter[str],
) -> Iterator[CallEvidence]:
    scope = _child_scope(parent, node)
    if scope is None:
        return
    caller = ".".join(filter(None, (owner, node.name)))
    for expression in _scope_nodes(node.body):
        if not isinstance(expression, ast.Call) or not isinstance(expression.func, ast.Name):
            continue
        name, line = expression.func.id, expression.func.lineno
        target = targets.get(name)
        if target is None:
            continue
        resolution = "syntax"
        if scope.lookup(name).is_global():
            if writes[name] != 1 or writes["*"]:
                resolution = "ambiguous"
            elif target.lineno <= node.lineno and not target.decorator_list:
                resolution = "local_binding"
        yield CallEvidence(caller, name, name, None, "direct_call", line, resolution)
