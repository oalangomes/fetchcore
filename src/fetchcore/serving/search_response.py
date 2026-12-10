"""Optional representations of the complete SDK search response mapping."""

from collections import Counter
from collections.abc import Callable
import json
from typing import Literal, TypeGuard

SearchResponseFormat = Literal["full", "f1"]

_F1_FORMAT = "F1"
_F1_VERSION = 1
_F1_PROVENANCE = frozenset({
    "source_ref", "slice_ref", "revision", "checksum", "line_start", "line_end", "provenance",
})


def serialize_search_response(
    payload: dict[str, object], *, response_format: SearchResponseFormat = "full",
) -> dict[str, object]:
    """Represent a complete search mapping in the requested format."""
    if response_format == "full":
        return payload
    if response_format != "f1":
        raise ValueError(f"unsupported search response format: {response_format}")
    return {
        "format": _F1_FORMAT,
        "version": _F1_VERSION,
        "search": True,
        "payload": _map_results(payload, _pack_hit),
    }


def decode_search_response_f1(envelope: object) -> dict[str, object]:
    """Restore the complete mapping from a parsed F1 v1 search response."""
    if not isinstance(envelope, dict) or envelope.get("format") != _F1_FORMAT:
        raise ValueError("unsupported format")
    version = envelope.get("version")
    if type(version) is not int or version != _F1_VERSION:
        raise ValueError("unsupported format version")
    if (
        envelope.keys() != {"format", "version", "search", "payload"}
        or envelope["search"] is not True
        or not isinstance(envelope["payload"], dict)
    ):
        raise ValueError("invalid envelope")
    return _map_results(envelope["payload"], _unpack_hit)


def _map_results(
    payload: dict[str, object], transform: Callable[[object], object],
) -> dict[str, object]:
    results = payload.get("results")
    if not isinstance(results, list):
        return payload
    return {**payload, "results": [transform(hit) for hit in results]}


def _provenance_key(value: object) -> str:
    # JSON identity also distinguishes bool/int and int/float values.
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"),
                      sort_keys=True, allow_nan=False)


def _eligible(observations: object) -> TypeGuard[list[dict[str, object]]]:
    return (
        isinstance(observations, list)
        and bool(observations)
        and all(isinstance(obs, dict) for obs in observations)
    )


def _pack_hit(hit: object) -> object:
    if not isinstance(hit, dict):
        raise ValueError("search hits must be JSON objects")
    observations = hit.get("observations")
    if not _eligible(observations):
        return hit
    fields = {key: value for key, value in hit.items() if key != "observations"}
    split = [
        (
            {key: value for key, value in obs.items() if key not in _F1_PROVENANCE},
            {key: obs[key] for key in sorted(_F1_PROVENANCE & obs.keys())},
        )
        for obs in observations
    ]
    keys = [_provenance_key(provenance) for _, provenance in split]
    common_key, _ = Counter(keys).most_common(1)[0]
    shared = split[keys.index(common_key)][1]
    entries: list[object] = []
    for (body, provenance), key in zip(split, keys, strict=True):
        if key == common_key:
            entries.append(body)
            continue
        overrides = {
            field: value
            for field, value in provenance.items()
            if field not in shared or _provenance_key(value) != _provenance_key(shared[field])
        }
        drops = sorted(shared.keys() - provenance.keys())
        entries.append([body, overrides, drops])
    return [fields, shared, entries]


def _body_fields(body: object, forbidden: set[str] | frozenset[str]) -> dict[str, object]:
    if not isinstance(body, dict) or not forbidden.isdisjoint(body):
        raise ValueError("colliding field identity")
    return body


def _provenance_fields(provenance: object) -> dict[str, object]:
    if not isinstance(provenance, dict) or not provenance.keys() <= _F1_PROVENANCE:
        raise ValueError("invalid provenance fields")
    return provenance


def _row(value: object) -> list[object]:
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError("invalid row shape")
    return value


def _unpack_hit(hit: object) -> object:
    if isinstance(hit, dict):
        if _eligible(hit.get("observations")):
            raise ValueError("unnormalized observation list")
        return hit
    fields, shared_fields, entries = _row(hit)
    fields = _body_fields(fields, {"observations"})
    shared = _provenance_fields(shared_fields)
    if not isinstance(entries, list):
        raise ValueError("invalid row shape")
    if not entries:
        raise ValueError("empty normalized observation list")
    observations = []
    for entry in entries:
        body: object
        if isinstance(entry, dict):
            body, provenance = entry, shared
        else:
            body, override_fields, drops = _row(entry)
            overrides = _provenance_fields(override_fields)
            if not isinstance(drops, list):
                raise ValueError("invalid row shape")
            if not all(isinstance(key, str) and key in shared for key in drops):
                raise ValueError("invalid absent-field exception")
            if len(drops) != len(set(drops)) or not overrides.keys().isdisjoint(drops):
                raise ValueError("colliding provenance exceptions")
            provenance = {
                **{key: value for key, value in shared.items() if key not in drops},
                **overrides,
            }
        observations.append({**_body_fields(body, _F1_PROVENANCE), **provenance})
    return {**fields, "observations": observations}
