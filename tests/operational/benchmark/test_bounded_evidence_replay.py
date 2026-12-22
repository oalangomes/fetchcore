"""Synthetic controls for the offline #308 representation experiments."""

from importlib import import_module
from pathlib import Path

import pytest

from fetchcore.serving.search_response import decode_search_response_f1, serialize_search_response


@pytest.fixture
def replay(monkeypatch):
    directory = Path(__file__).resolve().parents[3] / "benchmarks" / "evidence-context-yield"
    monkeypatch.syspath_prepend(str(directory))
    return import_module("bounded_evidence_replay")


def test_entry_table_preserves_hit_provenance_and_occurrences(replay):
    payload = {
        "results": [
            {
                "id": "same",
                "observations": [
                    {"value": value, "line_start": line, "source_ref": None}
                    for value in (True, 1, True)
                ] + [{"value": True, "line_start": line}],
            }
            for line in (2, 4)
        ],
        "metadata": {"output_truncated": True},
    }
    f1 = serialize_search_response(payload, response_format="f1")
    table = replay.pack_entries(f1)

    assert "entry_table" in table
    with pytest.raises(ValueError, match="invalid envelope"):
        decode_search_response_f1(table)
    restored = decode_search_response_f1(replay.restore_entries(table))
    assert replay.json_identity(restored) == replay.json_identity(payload)

    table["payload"]["results"][0][2][0] = -1
    with pytest.raises(ValueError, match="invalid experiment table reference"):
        replay.restore_entries(table)


def test_common_fields_can_keep_the_public_decoder_and_explicit_absence(replay):
    payload = {
        "results": [{
            "id": "candidate",
            "observations": [
                {"value": "shared", "source_ref": "r", "line_start": 1},
                {"value": "shared", "source_ref": "r", "line_start": 1},
                *({"value": "distinct", "revision": str(n), "line_start": 1} for n in range(20)),
            ],
        }],
    }
    f1 = serialize_search_response(payload, response_format="f1")
    candidate = replay.common_fields_f1(f1)
    assert candidate["payload"]["results"][0][1] == {"line_start": 1}
    assert len(replay.compact(candidate)) < len(replay.compact(f1))
    assert replay.json_identity(decode_search_response_f1(candidate)) == replay.json_identity(payload)
