"""Extend the pinned #76 read-only capture with full responses and source reads."""

from collections import Counter
from functools import partial
from time import perf_counter_ns
from unittest.mock import patch

import capture
from fetchcore.application.service import SearchRequest, SourceReadRequest
from fetchcore.retrieval.source_ref import format_source_ref


def main():
    measure_baseline = capture.measure

    def measure(operation, inspect, solr_calls):
        def keep_response(response, row):
            return {**inspect(response, row), "payload": row}

        quality, sample = measure_baseline(operation, keep_response, solr_calls)
        if isinstance(operation, partial) and isinstance(request := operation.args[0], SearchRequest):
            service = operation.func.__self__
            source_reads = []
            seen = set()
            for result in quality["payload"]["results"]:
                # Source reads validate the file checksum. The hit checksum identifies its slice.
                selector = {
                    "repository": request.repository,
                    "source_ref": result["source_ref"],
                    "revision": result["revision"],
                    "checksum": result["metadata"]["source_checksum"],
                    "line_start": result["line_start"],
                    "line_end": result["line_end"],
                }
                key = tuple(selector.values())
                if key in seen:
                    continue
                seen.add(key)
                solr_calls.clear()
                started = perf_counter_ns()
                source = service.get_source(SourceReadRequest(**selector))
                acquisition_us = round((perf_counter_ns() - started) / 1000)
                started = perf_counter_ns()
                row = source.to_mapping()
                capture.compact_json(row)
                encoding_us = round((perf_counter_ns() - started) / 1000)
                capture.require(
                    row["repository"] == selector["repository"]
                    and row["revision"] == selector["revision"]
                    and row["source_ref"] == format_source_ref(request.repository, result["source"])
                    and row["line_start"] == selector["line_start"]
                    and row["line_end"] <= selector["line_end"]
                    and (row["truncated"] or row["line_end"] == selector["line_end"]),
                    "source follow-up differs from the pinned selector",
                )
                source_reads.append({
                    "request": selector,
                    "payload": row,
                    "sdk_acquisition_us": acquisition_us,
                    "mapping_and_json_us": encoding_us,
                    "solr_requests": dict(Counter(method for method, _ in solr_calls)),
                })
            sample["source_reads"] = source_reads
        return quality, sample

    # The pinned driver owns profile, snapshot, Git and read-only transport checks.
    with patch.object(capture, "measure", measure):
        capture.main()


if __name__ == "__main__":
    main()
