"""Test-only model for a closed, wholly synthetic global-eligibility gate.

This is deliberately not imported by application code and is not a production trust
mechanism. Its only premise is that the fixture records below are authored synthetic
constants, not values derived from user/project data. It tests deterministic gate
behavior under that premise; it cannot authenticate real provenance.
"""
from __future__ import annotations

from dataclasses import dataclass


# Closed test corpus: each record is authored here and carries no observed/private data.
_FIXTURE_RECORDS = {
    "fixture-a": ("synthetic-project-a", "check.alpha", "pass"),
    "fixture-b": ("synthetic-project-b", "check.alpha", "pass"),
}
_ALLOWED_CHECKS = frozenset({"check.alpha"})
_ALLOWED_RESULTS = frozenset({"pass", "fail", "unknown"})


@dataclass(frozen=True)
class SyntheticEvidence:
    fixture_id: str
    project_id: str
    check_id: str
    result: str


@dataclass(frozen=True)
class SyntheticCandidate:
    schema_version: int
    check_id: str
    result: str
    evidence: tuple[SyntheticEvidence, ...]
    text: str = ""


def evidence_for(fixture_id: str) -> SyntheticEvidence:
    """Return a record from the closed test corpus; unknown IDs fail closed."""
    project_id, check_id, result = _FIXTURE_RECORDS[fixture_id]
    return SyntheticEvidence(fixture_id, project_id, check_id, result)


def eligible_under_synthetic_premise(candidate: SyntheticCandidate) -> bool:
    """Deterministic test oracle only; never use as a runtime eligibility checker."""
    if candidate.schema_version != 1 or candidate.text:
        return False
    if candidate.check_id not in _ALLOWED_CHECKS or candidate.result not in _ALLOWED_RESULTS:
        return False
    if len(candidate.evidence) < 2:
        return False

    seen_fixtures: set[str] = set()
    seen_projects: set[str] = set()
    for item in candidate.evidence:
        expected = _FIXTURE_RECORDS.get(item.fixture_id)
        if expected is None or expected != (item.project_id, item.check_id, item.result):
            return False
        if item.check_id != candidate.check_id or item.result != candidate.result:
            return False
        if item.fixture_id in seen_fixtures or item.project_id in seen_projects:
            return False
        seen_fixtures.add(item.fixture_id)
        seen_projects.add(item.project_id)
    return True
