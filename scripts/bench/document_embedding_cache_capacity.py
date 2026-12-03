"""Measure FIFO capacity using the document materializer's real batch and cache paths."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from fetchcore.retrieval.document_embeddings import DocumentEmbeddingCache, embed_document_batch
from fetchcore.retrieval.embedding import ProjectionV3EmbeddingSerializer
from fetchcore.telemetry import IndexEmbeddingTelemetry


class FixtureProvider:
    provider_id = "fixture"
    model_id = "fixture-v1"
    document_cache_fingerprint = "fixture-wire-v1"

    def embed(self, texts: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
        return tuple(
            (int.from_bytes(hashlib.sha256(text.encode()).digest()[:3]) / 2**24,) * 768
            for text in texts
        )


def run(documents: int, max_entries: int) -> None:
    inputs = tuple(f"projected distinct text {i}" for i in range(documents))
    serializer = ProjectionV3EmbeddingSerializer()
    provider = FixtureProvider()
    with TemporaryDirectory(prefix="fetchcore-document-cache-") as directory:
        cache = DocumentEmbeddingCache(
            Path(directory) / "vectors", source_scope="fixture",
            deployment_identity="fixture-v1", max_entries=max_entries,
        )
        for stage, texts in (
            ("initial_rebuild", inputs),
            ("same_order_rebuild", inputs),
            ("reverse_order_rebuild", inputs[::-1]),
            ("edited_input_sync", ("one edited input",)),
        ):
            metrics = IndexEmbeddingTelemetry()
            expected = provider.embed(texts)
            vectors = []
            started = monotonic()
            for offset in range(0, len(texts), 100):
                vectors.extend(embed_document_batch(
                    texts[offset:offset + 100], provider=provider, dimensions=768,
                    serializer=serializer, repository="fixture", timer=monotonic,
                    metrics=metrics, cache=cache,
                ))
            wall_ms = round((monotonic() - started) * 1000, 2)
            if tuple(vectors) != expected:
                raise RuntimeError(f"{stage} did not preserve vector values and order")
            database = cache.directory / "document-embeddings-v1.sqlite3"
            print(json.dumps({
                "stage": stage,
                "wall_ms": wall_ms,
                "database_bytes": database.stat().st_size,
                **metrics.sync(duration_ms=round(wall_ms), backend_writes=0, backend_deletes=0).to_mapping(),
            }, sort_keys=True))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--documents", type=int, default=6144)
    parser.add_argument("--max-entries", type=int, default=2048)
    options = parser.parse_args()
    if options.documents < 1 or not 1 <= options.max_entries <= 65_536:
        parser.error("documents must be positive and max-entries must be between 1 and 65536")
    run(options.documents, options.max_entries)


if __name__ == "__main__":
    main()
