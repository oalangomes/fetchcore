"""Private, blind reference checks and a human-led review assisted by AI."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath

from corpus import sha256
from study_analysis import grade


def check_references(answers: list[dict], tasks: dict, registration: dict, corpora: dict[str, Path]) -> dict:
    """Check normalized citations against the pinned manifest and actual bytes, with no arm key."""
    workspaces = {}
    for corpus in {tasks[answer["task"]]["corpus"] for answer in answers}:
        pinned = registration["corpora"][corpus]
        root = corpora[corpus]
        manifest_file = root / "files.json"
        if sha256(manifest_file) != pinned["manifest_sha256"]:
            raise ValueError("reference manifest differs from the original freeze")
        workspaces[corpus] = (root / "workspace", json.loads(manifest_file.read_text()), pinned)

    checks = {}
    for answer in answers:
        identifier = answer["id"]
        if identifier in checks:
            raise ValueError("duplicate blind identifier")
        workspace, manifest, frozen = workspaces[tasks[answer["task"]]["corpus"]]
        results = []
        for ref in answer["references"]:
            raw = ref["path"]
            path = PurePosixPath(raw)
            start, end = ref["line_start"], ref["line_end"]
            code = None
            candidate = workspace / path
            if (path.is_absolute() or raw != path.as_posix() or ".." in path.parts or raw not in manifest
                    or candidate.resolve() != workspace.resolve() / path or not candidate.is_file()):
                code = "path"
            elif ref["repository"] != frozen["repository"] or ref["revision"] != frozen["revision"]:
                code = "repository_or_revision"
            else:
                source = candidate.read_bytes()
                if ref["sha256"] != manifest[raw] or hashlib.sha256(source).hexdigest() != manifest[raw]:
                    code = "checksum"
                elif (type(start) is not int or type(end) is not int or not 1 <= start <= end
                      or end > len(source.decode("utf-8", errors="replace").splitlines())):
                    code = "span"
            results.append({"reference": ref, "verified": code is None, "issue": code})
        checks[identifier] = {
            "references": results, "invalid_from_participant": answer["invalid_references"],
            "needs_human_review": (
                not results or any(not entry["verified"] for entry in results) or bool(answer["invalid_references"])
            ),
        }
    return checks


def resolve_assisted_reviews(blind: list[dict], rubric: dict, reviews: list[dict], checks: dict) -> dict:
    """The human owns the final rating. A blind AI opinion is supplemental and separately labeled."""
    ids = {row["id"]: row["task"] for row in blind}
    if len(ids) != len(blind) or set(ids) != checks.keys():
        raise ValueError("blind IDs and deterministic check inventory differ")
    indexed = {}
    human_reviewers = set()
    ai_reviewers = set()
    for review in reviews:
        identifier, reviewer, role = review["id"], review["reviewer"], review["role"]
        if (identifier not in ids or not isinstance(reviewer, str) or not reviewer.strip()
                or role not in {"human", "ai", "human_resolution"} or (identifier, role) in indexed):
            raise ValueError("invalid or duplicate participant in assisted review")
        if role == "ai":
            if any(not isinstance(review.get(key), str) or not review[key].strip()
                   for key in ("model", "provider", "session_id")):
                raise ValueError("AI judgment requires model, provider and independent session receipt")
            ai_reviewers.add((reviewer, review["provider"], review["model"]))
        else:
            human_reviewers.add(reviewer)
        indexed[identifier, role] = (review, grade(rubric[ids[identifier]], review))
    if len(ai_reviewers) > 1:
        raise ValueError("this protocol uses one supplemental AI evaluator")
    if len(human_reviewers) > 1:
        raise ValueError("this protocol uses one responsible human reviewer")

    resolved = {}
    for identifier in ids:
        check = checks[identifier]
        human = indexed.get((identifier, "human"))
        ai = indexed.get((identifier, "ai"))
        resolution = indexed.get((identifier, "human_resolution"))
        if resolution:
            rationale = resolution[0].get("rationale")
            if not human or not ai or not isinstance(rationale, str) or not rationale.strip():
                raise ValueError("human resolution requires both recorded judgments and a rationale")
        if not human or not ai:
            resolved[identifier] = None
            continue
        if human[0]["reviewer"] == ai[0]["reviewer"]:
            raise ValueError("human and AI provenance must be separate")
        disagree = any(human[1][key] != ai[1][key] for key in ("facts", "critical_error", "extras"))
        requires_resolution = disagree or human[1]["critical_error"] or ai[1]["critical_error"] or check["needs_human_review"]
        final = resolution[1] if resolution else human[1] if not requires_resolution else None
        resolved[identifier] = final | {
            "unblinded": human[1]["unblinded"] or ai[1]["unblinded"] or (resolution is not None and resolution[1]["unblinded"]),
            "ai_disagreement": disagree, "human_resolution": resolution is not None,
            "reference_review_required": check["needs_human_review"],
        } if final is not None else None
    return resolved
