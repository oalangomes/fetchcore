"""Verify the serving codec against synthetic and frozen search responses."""

from copy import deepcopy
import hashlib
import json
import lzma
import os
from pathlib import Path

import pytest

from fetchcore.serving.search_response import decode_search_response_f1, serialize_search_response


@pytest.fixture
def payload():
    observed = {
        "value": "ação 🧪",
        "category": "identifier",
        "subtype": "symbol",
        "source_ref": "repository://r/a.py",
        "revision": "older",
        "checksum": None,
        "line_start": 1,
        "line_end": 2,
        "provenance": "extractor-a",
    }
    alternative = {
        **observed,
        "revision": "new",
        "provenance": "extractor-b",
        "source_ref": None,
        "attributes": {},
        "line_start": True,
        "line_end": 2.0,
    }
    del alternative["checksum"]
    return {
        "status": "partial",
        "coverage": {"scan_complete": False},
        "version": 99,
        "format": "payload-value",
        "results": [
            {
                "id": "same-id",
                "source_ref": "repository://r/a.py",
                "revision": "new",
                "checksum": "candidate-checksum",
                "line_start": 8,
                "observations": [observed, alternative, observed, {**observed, "checksum": ""}],
                "relationships": [
                    {"status": "observed"},
                    {"status": "resolved"},
                    {"status": "ambiguous"},
                    {"status": "inconclusive", "target": None},
                ],
                "query_matches": [{"signals": ["x", "x"], "provenance": "separate source"}],
            },
            {"id": "same-id", "observations": None},
            {"id": "empty", "observations": []},
            {"id": "missing"},
            {"id": "other", "observations": [alternative]},
        ],
    }


def test_f1_round_trip_keeps_types_presence_and_multiplicity(payload):
    original = deepcopy(payload)
    f1 = serialize_search_response(payload, response_format="f1")
    wire = json.dumps(f1, ensure_ascii=False)
    assert wire == json.dumps(
        serialize_search_response(payload, response_format="f1"), ensure_ascii=False,
    )
    assert json.dumps(decode_search_response_f1(json.loads(wire)), sort_keys=True) == json.dumps(
        original, sort_keys=True,
    )
    assert payload == original


@pytest.mark.parametrize("version", [None, True, "1", 2])
def test_f1_rejects_incompatible_version(version, payload):
    wire = serialize_search_response(payload, response_format="f1")
    with pytest.raises(ValueError, match="unsupported format version"):
        decode_search_response_f1({**wire, "version": version})


@pytest.mark.parametrize(
    "mutation, error",
    [
        ("body", "colliding field identity"),
        ("overlap", "colliding provenance exceptions"),
        ("unknown_drop", "invalid absent-field exception"),
    ],
)
def test_f1_rejects_invalid_provenance_exceptions(mutation, error, payload):
    wire = serialize_search_response(payload, response_format="f1")
    hit = wire["payload"]["results"][0]
    shared_observation, (_, overrides, drops), *_ = hit[2]
    if mutation == "body":
        shared_observation["checksum"] = None
    elif mutation == "overlap":
        overrides[drops[0]] = None
    else:
        drops.append("slice_ref")
    with pytest.raises(ValueError, match=error):
        decode_search_response_f1(wire)


def test_f1_round_trips_the_frozen_ranked_capture():
    archive = os.environ.get("FETCHCORE_PRIVATE_BENCHMARK_ROOT")
    if not archive:
        pytest.skip("requires the authorized frozen benchmark checkout")
    artifacts = Path(archive) / "benchmarks/evidence-context-yield/artifacts"
    capture = artifacts / "solrcloud-v31-full-response.json.xz"
    report = json.loads((artifacts / "payload-efficiency.json").read_text(encoding="utf-8"))
    assert hashlib.sha256(capture.read_bytes()).hexdigest() == report["full_capture_sha256"]
    with lzma.open(capture, "rt", encoding="utf-8") as stream:
        bundle = json.load(stream)
    ranked = 0
    for name, cell in bundle["observations"].items():
        if "/" not in name:
            continue
        for sample in cell["samples"]:
            original = cell["results"][sample["result"]]["payload"]
            wire = json.dumps(serialize_search_response(original, response_format="f1"))
            decoded = decode_search_response_f1(json.loads(wire))
            assert json.dumps(decoded, sort_keys=True) == json.dumps(original, sort_keys=True)
            ranked += 1
    assert ranked == 130
