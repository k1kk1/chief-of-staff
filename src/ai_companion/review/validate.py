"""Pure validation of structured reviewer responses (detailed design §10.3).

This module validates a response only. It does not call a provider, access the
store, publish knowledge, or establish global-sharing eligibility.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from math import ceil
MAX_MEMORY_CHARS = 300
MAX_SKILL_CHARS = 8000
MAX_SUMMARY_CHARS = 80


class InvalidReviewResponse(ValueError):
    """A reviewer response is malformed, incomplete, or outside its contract."""


@dataclass(frozen=True)
class Proposal:
    type: str
    target_id: str | None
    scope: str
    summary: str
    candidate_text: str
    evidence_refs: tuple[str, ...]
    uncertainties: tuple[str, ...]
    requires_global_eligibility: bool


@dataclass(frozen=True)
class ReviewResult:
    action: str
    proposals: tuple[Proposal, ...]
    needs_evidence: tuple[str, ...]


def validate_response(
    raw_response: str,
    *,
    digest_id: str,
    project_id: str,
    input_text: str,
    max_input_tokens: int,
) -> ReviewResult:
    """Validate JSON and bind every proposal to the supplied digest/project.

    ``max_input_tokens`` is enforced using the design's conservative
    chars/3 estimate. Global candidates are identified for a later eligibility
    gate; this validator never certifies or publishes them.
    """
    if not isinstance(input_text, str):
        raise InvalidReviewResponse("invalid_input")
    if (isinstance(max_input_tokens, bool) or not isinstance(max_input_tokens, int)
            or max_input_tokens < 1 or ceil(len(input_text) / 3) > max_input_tokens):
        raise InvalidReviewResponse("input_limit")
    if not isinstance(digest_id, str) or not digest_id or not isinstance(project_id, str) or not project_id:
        raise InvalidReviewResponse("invalid_context")
    if not isinstance(raw_response, str):
        raise InvalidReviewResponse("invalid_response_type")
    try:
        value = json.loads(raw_response)
    except (ValueError, TypeError):
        raise InvalidReviewResponse("invalid_json") from None
    if not isinstance(value, dict) or set(value) != {"action", "proposals", "needs_evidence"}:
        raise InvalidReviewResponse("invalid_top_level_fields")

    action = value["action"]
    if not isinstance(action, str) or action not in {"learn_none", "propose_memory", "propose_skill", "propose_patch", "needs_evidence"}:
        raise InvalidReviewResponse("invalid_action")
    proposals_raw = value["proposals"]
    evidence_raw = value["needs_evidence"]
    if not isinstance(proposals_raw, list) or not isinstance(evidence_raw, list):
        raise InvalidReviewResponse("invalid_collection")
    if any(not isinstance(ref, str) or not ref for ref in evidence_raw) or len(evidence_raw) > 3:
        raise InvalidReviewResponse("invalid_needs_evidence")

    expected_types = {
        "learn_none": set(),
        "needs_evidence": set(),
        "propose_memory": {"memory"},
        "propose_skill": {"skill_new"},
        "propose_patch": {"skill_patch"},
    }[action]
    if action in {"learn_none", "needs_evidence"}:
        if proposals_raw:
            raise InvalidReviewResponse("unexpected_proposals")
        if (action == "needs_evidence") != bool(evidence_raw):
            raise InvalidReviewResponse("action_evidence_mismatch")
    elif not proposals_raw or evidence_raw:
        raise InvalidReviewResponse("action_proposal_mismatch")

    proposals: list[Proposal] = []
    fields = {"type", "target_id", "scope", "summary", "candidate_text", "evidence_refs", "uncertainties"}
    for item in proposals_raw:
        if not isinstance(item, dict) or set(item) != fields:
            raise InvalidReviewResponse("invalid_proposal_fields")
        kind, target, scope = item["type"], item["target_id"], item["scope"]
        summary, text = item["summary"], item["candidate_text"]
        refs, uncertainties = item["evidence_refs"], item["uncertainties"]
        if not isinstance(kind, str) or kind not in {"memory", "skill_new", "skill_patch"} or kind not in expected_types:
            raise InvalidReviewResponse("action_proposal_type_mismatch")
        if kind == "skill_patch":
            if not isinstance(target, str) or not target.strip():
                raise InvalidReviewResponse("invalid_target")
        elif target is not None and (not isinstance(target, str) or not target.strip()):
            raise InvalidReviewResponse("invalid_target")
        if not isinstance(scope, str) or scope not in {project_id, "global"}:
            raise InvalidReviewResponse("scope_mismatch")
        if not isinstance(summary, str) or len(summary) > MAX_SUMMARY_CHARS:
            raise InvalidReviewResponse("invalid_summary")
        limit = MAX_MEMORY_CHARS if kind == "memory" else MAX_SKILL_CHARS
        if not isinstance(text, str) or not text or len(text) > limit:
            raise InvalidReviewResponse("invalid_candidate_text")
        if not isinstance(refs, list) or refs != [digest_id]:
            raise InvalidReviewResponse("evidence_mismatch")
        if (not isinstance(uncertainties, list)
                or any(not isinstance(entry, str) for entry in uncertainties)):
            raise InvalidReviewResponse("invalid_uncertainties")
        proposals.append(Proposal(
            type=kind,
            target_id=target,
            scope=scope,
            summary=summary,
            candidate_text=text,
            evidence_refs=(digest_id,),
            uncertainties=tuple(uncertainties),
            requires_global_eligibility=(scope == "global"),
        ))
    return ReviewResult(action, tuple(proposals), tuple(evidence_raw))
