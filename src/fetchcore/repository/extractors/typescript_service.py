"""Operator-authorized TypeScript semantic acquisition over admitted sources."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, replace
from functools import lru_cache
from hashlib import file_digest, sha256
from importlib.metadata import PackageNotFoundError, version as installed_version
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import ClassVar

from fetchcore.knowledge.evidence import SymbolEvidence
from fetchcore.knowledge.structure import DeclarationIdentity, required_text
from fetchcore.repository.extractors.frameworks.express import ExpressRouteResolver
from fetchcore.repository.extractors.frameworks.mongoose import MongooseModelResolver
from fetchcore.repository.indexing import KnowledgeDocument, RepositoryIndexConfig, _source_ref
from fetchcore.repository.safe_scan import SafeSource
from fetchcore.repository.semantic import SemanticEvidenceEnvelope, SemanticRelationEvidence
from fetchcore.repository.semantic_indexing import (
    KnowledgeCorpusResolver, KnowledgeDocumentEnricher, KnowledgeSourceInterpreter,
)
from fetchcore.retrieval.contracts import KnowledgeSearchError

_LANGUAGE = frozenset({"javascript", "typescript"})
_SUFFIXES = frozenset({".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"})
_BASIS = "typescript-language-service"
_RESOLUTIONS = frozenset({"exact-unique", "ambiguous", "unresolved", "unsupported"})
_RUNNER = Path(__file__).with_suffix(".cjs")


def _unavailable() -> KnowledgeSearchError:
    return KnowledgeSearchError(
        "TypeScript acquisition requires fetchcore[structure], an operator-configured compiler and Node.js",
        category="semantic_producer_unavailable",
    )


def _invalid() -> KnowledgeSearchError:
    return KnowledgeSearchError(
        "TypeScript acquisition returned incompatible evidence or provenance",
        category="semantic_producer_invalid",
    )


def _object(value: object) -> dict[str, object]:
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        raise _invalid()
    return value


def _checksum(path: Path) -> str:
    stat = path.stat()
    return _file_identity(path, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)


@lru_cache(maxsize=16)
def _file_identity(path: Path, inode: int, size: int, mtime: int, ctime: int) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


@dataclass(frozen=True)
class _Anchor:
    path: str
    checksum: str
    start: int
    column: int
    end: int
    end_column: int

    @classmethod
    def load(
        cls, raw: Mapping[str, object], sources: Mapping[str, _AdmittedSource],
    ) -> _Anchor:
        path = required_text(raw, "path")
        source = sources.get(path)
        columns = raw.get("span")
        if (source is None or raw.get("checksum") != source.checksum
                or not isinstance(columns, list) or len(columns) != 4
                or any(type(value) is not int for value in columns)):
            raise _invalid()
        start, column, end, end_column = columns
        if not 1 <= start <= end <= len(source.lines):
            raise _invalid()
        if (not 0 <= column <= len(source.lines[start - 1]) // 2
                or not 0 <= end_column <= len(source.lines[end - 1]) // 2
                or (start == end and column >= end_column)):
            raise _invalid()
        return cls(path, source.checksum, start, column, end, end_column)

    def mapping(self, repository: str) -> dict[str, object]:
        return {
            "source_ref": _source_ref(repository, self.path),
            "checksum": self.checksum,
            "span": [self.start, self.column, self.end, self.end_column],
        }


@dataclass(frozen=True)
class _AdmittedSource:
    checksum: str
    lines: tuple[bytes, ...]


@dataclass(frozen=True)
class _Observation:
    anchor: _Anchor
    expression: str
    kind: str
    resolution: str
    target: _Anchor | None
    target_name: str | None
    target_kind: str | None
    target_container: str | None
    receiver: _Anchor | None
    reason: str | None = None

    @classmethod
    def load(
        cls, value: object, sources: Mapping[str, _AdmittedSource],
    ) -> _Observation:
        raw = _object(value)
        anchor = _Anchor.load(raw, sources)
        expression = required_text(raw, "expression")
        kind = required_text(raw, "kind")
        resolution = required_text(raw, "resolution")
        if kind not in {"calls", "references"} or resolution not in _RESOLUTIONS:
            raise _invalid()
        reason = raw.get("reason")
        if reason is not None and (reason != "observed_mutation" or resolution != "unresolved"):
            raise _invalid()
        raw_receiver = raw.get("receiver")
        if reason is not None and raw_receiver is not None:
            raise _invalid()
        receiver = (
            _Anchor.load(_object(raw_receiver), sources) if raw_receiver is not None else None
        )
        lines = list(sources[anchor.path].lines[anchor.start - 1:anchor.end])
        lines[-1] = lines[-1][:anchor.end_column * 2]
        lines[0] = lines[0][anchor.column * 2:]
        observed = "\n".join(line.decode("utf-16-le") for line in lines)
        if observed != re.sub(r"\r\n?|[\u2028\u2029]", "\n", expression):
            raise _invalid()
        if resolution != "exact-unique":
            if raw.get("target") is not None:
                raise _invalid()
            return cls(
                anchor, expression, kind, resolution, None, None, None, None, receiver,
                "observed_mutation" if reason is not None else None,
            )
        target = _object(raw.get("target"))
        name = required_text(target, "name")
        target_kind = required_text(target, "kind")
        container = target.get("container")
        if target_kind not in {"method", "function"} or (
            container is not None and (not isinstance(container, str) or not container)
        ):
            raise _invalid()
        return cls(
            anchor, expression, kind, resolution, _Anchor.load(target, sources),
            name, target_kind, container, receiver,
        )


def _covering(
    documents: list[KnowledgeDocument], anchor: _Anchor,
) -> list[KnowledgeDocument]:
    return [
        doc for doc in documents
        if doc.line_start <= anchor.start <= anchor.end <= doc.line_end
    ]


def _smallest_document(documents: list[KnowledgeDocument]) -> KnowledgeDocument:
    return min(documents, key=lambda doc: (doc.line_end - doc.line_start, doc.line_start, doc.id))


def _target(
    observation: _Observation, documents: list[KnowledgeDocument],
) -> tuple[KnowledgeDocument, SymbolEvidence] | None:
    anchor = observation.target
    if anchor is None:
        return None
    covering = _covering(documents, anchor)
    matches = {
        symbol for doc in covering for symbol in doc.evidence.declarations
        if symbol.identity is not None and symbol.name == observation.target_name
        and symbol.kind == observation.target_kind
        and (symbol.line_start, symbol.line_end) == (anchor.start, anchor.end)
    }
    if len(matches) == 1:
        symbol, = matches
        return _smallest_document([
            doc for doc in covering if symbol in doc.evidence.declarations
        ]), symbol
    if matches or not observation.target_container or not observation.target_name:
        return None

    # The base parser may expose the object without indexing its shorthand methods.
    parents = {
        symbol for doc in covering for symbol in doc.evidence.declarations
        if symbol.identity is not None and symbol.name == observation.target_container
        and symbol.line_start <= anchor.start <= anchor.end <= symbol.line_end
    }
    if len(parents) != 1:
        return None
    parent, = parents
    assert parent.identity is not None
    doc = _smallest_document([doc for doc in covering if parent in doc.evidence.declarations])
    qualified = f"{parent.identity.qualified_name}.{observation.target_name}"
    identity = DeclarationIdentity(doc.repository, doc.path, doc.language, "method", qualified)
    return doc, SymbolEvidence(
        observation.target_name, "method", anchor.start, anchor.end, qualified,
        container=parent.name, identity=identity, parent_identity=parent.identity.key,
    )


def _owner(
    covering: list[KnowledgeDocument], anchor: _Anchor,
) -> tuple[KnowledgeDocument, str | None]:
    declarations = {
        symbol for doc in covering for symbol in doc.evidence.declarations
        if symbol.identity is not None
        and symbol.line_start <= anchor.start <= anchor.end <= symbol.line_end
    }
    candidates = sorted(
        declarations, key=lambda symbol: (symbol.line_end - symbol.line_start, symbol.name),
    )
    if not candidates:
        doc = _smallest_document(covering)
        return doc, doc.source_ref
    symbol = candidates[0]
    if len(candidates) > 1 and (
        symbol.line_end - symbol.line_start == candidates[1].line_end - candidates[1].line_start
    ):
        return _smallest_document(covering), None
    assert symbol.identity is not None
    return _smallest_document([
        doc for doc in covering if symbol in doc.evidence.declarations
    ]), symbol.identity.key


@dataclass(frozen=True)
class TypeScriptRelationResolver:
    """Translate language-service declarations into canonical relations when proven."""

    compiler: Path
    node: Path
    compiler_version: str
    compiler_checksum: str
    runner_checksum: str
    indexing_contract_id: ClassVar[str] = "fetchcore.typescript-language-service"

    @property
    def indexing_contract_version(self) -> str:
        return f"1:ts-{self.compiler_version}:{self.compiler_checksum}:{self.runner_checksum}"

    def resolve(self, documents: tuple[KnowledgeDocument, ...]) -> tuple[KnowledgeDocument, ...]:
        raise _invalid()  # A source-only delta cannot replay this resolver.

    def resolve_admitted(
        self, documents: tuple[KnowledgeDocument, ...], sources: tuple[SafeSource, ...],
    ) -> tuple[KnowledgeDocument, ...]:
        by_path: dict[str, list[KnowledgeDocument]] = defaultdict(list)
        for doc in documents:
            if doc.language in _LANGUAGE:
                by_path[doc.path].append(doc)
        inputs = [
            {"path": source.relative, "checksum": source.checksum, "text": source.content}
            for source in sources if source.relative in by_path
            and Path(source.relative).suffix in _SUFFIXES
        ]
        if any("sha256:" + sha256(item["text"].encode()).hexdigest() != item["checksum"]
               for item in inputs):
            raise _invalid()
        if not inputs:
            return documents
        repository, revision = documents[0].repository, documents[0].revision
        admitted = {
            item["path"]: _AdmittedSource(item["checksum"], tuple(
                line.encode("utf-16-le") for line in re.split(r"\r\n?|[\n\u2028\u2029]", item["text"])
            )) for item in inputs
        }
        for path, source in admitted.items():
            for doc in by_path[path]:
                proof = doc.provenance
                if (doc.repository != repository or doc.revision != revision
                        or proof.repository != repository or proof.revision != revision
                        or proof.path != path or proof.source_checksum != source.checksum
                        or doc.source_ref != _source_ref(repository, path)
                        or proof.source_ref != doc.source_ref
                        or (proof.line_start, proof.line_end) != (doc.line_start, doc.line_end)):
                    raise _invalid()
        response = self._acquire(repository, revision, inputs)
        try:
            observations = [_Observation.load(value, admitted) for value in response]
        except (UnicodeError, ValueError) as exc:
            raise _invalid() from exc
        return self._normalize(documents, by_path, observations)

    def _acquire(
        self, repository: str, revision: str, sources: list[dict[str, str]],
    ) -> list[object]:
        request = {
            "repository": repository, "revision": revision,
            "compilerVersion": self.compiler_version, "sources": sources,
        }
        try:
            if (_checksum(self.compiler) != self.compiler_checksum
                    or _checksum(_RUNNER) != self.runner_checksum):
                raise _invalid()
            completed = subprocess.run(
                [str(self.node), "--max-old-space-size=512", str(_RUNNER), str(self.compiler)],
                input=json.dumps(request), capture_output=True, text=True, encoding="utf-8",
                cwd=_RUNNER.parent, env={}, timeout=90, check=True,
            )
        except (OSError, UnicodeError, subprocess.SubprocessError) as exc:
            raise KnowledgeSearchError(
                "TypeScript acquisition failed before publication", category="semantic_producer_failed",
            ) from exc
        try:
            result = _object(json.loads(completed.stdout))
        except (ValueError, RecursionError) as exc:
            raise _invalid() from exc
        relations = result.get("relations")
        if (type(result.get("protocol")) is not int or result["protocol"] != 1
                or result.get("repository") != repository or result.get("revision") != revision
                or result.get("compilerVersion") != self.compiler_version
                or not isinstance(relations, list) or len(relations) > 50000):
            raise _invalid()
        return relations

    def _normalize(
        self, documents: tuple[KnowledgeDocument, ...],
        by_path: Mapping[str, list[KnowledgeDocument]], observations: list[_Observation],
    ) -> tuple[KnowledgeDocument, ...]:
        targets: dict[_Observation, tuple[KnowledgeDocument, SymbolEvidence]] = {}
        declarations: dict[str, set[SymbolEvidence]] = defaultdict(set)
        by_identity: dict[str, set[SymbolEvidence]] = defaultdict(set)
        for observation in observations:
            if observation.target is None:
                continue
            target = _target(observation, by_path[observation.target.path])
            if target is not None:
                targets[observation] = target
                doc, symbol = target
                assert symbol.identity is not None
                by_identity[symbol.identity.key].add(symbol)
                if symbol not in doc.evidence.declarations:
                    declarations[doc.id].add(symbol)
        amended: dict[str, KnowledgeDocument] = {}
        for doc in documents:
            additional = sorted(
                (symbol for symbol in declarations.get(doc.id, ())
                 if symbol.identity is not None and len(by_identity[symbol.identity.key]) == 1),
                key=lambda symbol: (symbol.line_start, symbol.name),
            )
            if additional:
                amended[doc.id] = replace(doc, evidence=replace(
                    doc.evidence, declarations=(*doc.evidence.declarations, *additional),
                ))

        facts: dict[str, list[SemanticEvidenceEnvelope]] = defaultdict(list)
        relations: dict[str, list[SemanticRelationEvidence]] = defaultdict(list)
        for observation in observations:
            covering = _covering(by_path[observation.anchor.path], observation.anchor)
            if not covering:
                continue
            doc, owner = _owner([amended.get(doc.id, doc) for doc in covering], observation.anchor)
            target = targets.get(observation)
            resolution = observation.resolution
            proof = None
            if target is not None and observation.target is not None and owner is not None:
                target_doc, symbol = target
                assert symbol.identity is not None
                if len(by_identity[symbol.identity.key]) == 1:
                    proof = {
                        **observation.target.mapping(doc.repository),
                        "identity": symbol.identity.key,
                    }
                    relations[doc.id].append(SemanticRelationEvidence(
                        observation.kind, observation.expression, "exact-unique", _BASIS,
                        target_doc.id, target_doc.source_ref, target_doc.path,
                        owner, symbol.identity.key, observation.anchor.start,
                    ))
                else:
                    resolution = "ambiguous"
            if resolution == "exact-unique" and proof is None:
                resolution = "unsupported"
            facts[doc.id].append(SemanticEvidenceEnvelope.from_payload(
                namespace="typescript", kind="definition", version="1",
                payload={
                    "kind": observation.kind, "expression": observation.expression,
                    "resolution": resolution, "source": observation.anchor.mapping(doc.repository),
                    "target": proof,
                    "owner": owner,
                    "receiver": observation.receiver.mapping(doc.repository)
                    if observation.receiver is not None else None,
                    **({"reason": observation.reason} if observation.reason is not None else {}),
                },
            ))
        result = []
        for original in documents:
            doc = amended.get(original.id, original)
            evidence = doc.evidence
            if doc.id in facts:
                evidence = replace(
                    evidence, semantic=(*evidence.semantic, *dict.fromkeys(facts[doc.id])),
                    relations=replace(evidence.relations, semantic=tuple(dict.fromkeys(
                        (*evidence.relations.semantic, *relations.get(doc.id, ())),
                    ))),
                )
            result.append(replace(doc, evidence=evidence) if evidence != original.evidence else original)
        return tuple(result)


@dataclass(frozen=True)
class TypeScriptKnowledgePack:
    resolver: TypeScriptRelationResolver
    grammar_version: str
    pack_id: str = "fetchcore.typescript-language-service"
    version: str = "1"

    @classmethod
    def authorized(cls, workspace: Path, repository: str) -> TypeScriptKnowledgePack | None:
        allowed = os.environ.get("FETCHCORE_TYPESCRIPT_REPOSITORIES", "").split(",")
        if repository not in {value.strip() for value in allowed if value.strip()}:
            return None
        compiler = Path(os.environ.get("FETCHCORE_TYPESCRIPT_COMPILER", ""))
        node_location = shutil.which("node")
        if not compiler.is_absolute() or node_location is None:
            raise _unavailable()
        try:
            grammar_version = installed_version("tree-sitter-language-pack")
            compiler = compiler.resolve(strict=True)
            node = Path(node_location).resolve(strict=True)
            if compiler.is_relative_to(workspace) or node.is_relative_to(workspace):
                raise _unavailable()
            package = _object(json.loads((compiler.parent.parent / "package.json").read_text()))
            if package.get("name") != "typescript":
                raise _unavailable()
            version = required_text(package, "version")
            resolver = TypeScriptRelationResolver(
                compiler, node, version, _checksum(compiler), _checksum(_RUNNER),
            )
        except (OSError, ValueError, PackageNotFoundError) as exc:
            raise _unavailable() from exc
        return cls(resolver, grammar_version)

    def matches(self, workspace: Path) -> bool:
        return True

    def configure(self, config: RepositoryIndexConfig, *, apply_defaults: bool) -> RepositoryIndexConfig:
        return config

    def source_interpreters(self) -> tuple[KnowledgeSourceInterpreter, ...]:
        return ()

    def semantic_enrichers(self) -> tuple[KnowledgeDocumentEnricher, ...]:
        return ()

    def corpus_resolvers(self) -> tuple[KnowledgeCorpusResolver, ...]:
        return (
            self.resolver,
            MongooseModelResolver(f"3:tree-sitter-{self.grammar_version}"),
            ExpressRouteResolver(f"2:tree-sitter-{self.grammar_version}"),
        )
