"""Apple Foundation Models direct learn provider."""
from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path

from .provider import ProviderError, ProviderTimeout

FM_PATH = "/usr/bin/fm"
DEFAULT_TIMEOUT = 120.0

# Structured response container; semantic validation remains validate_response's responsibility.
REVIEW_SCHEMA = {
    "type": "object",
    "required": ["action", "proposals", "needs_evidence"],
    "$defs": {"Proposal": {
        "type": "object", "title": "Proposal",
        "properties": {
            "type": {"type": "string"}, "target_id": {"type": "string"},
            "scope": {"type": "string"}, "candidate_text": {"type": "string"},
            "evidence_refs": {"type": "array", "items": {"type": "string"}},
            "uncertainties": {"type": "array", "items": {"type": "string"}},
            "summary": {"type": "string"},
        },
        "x-order": ["type", "target_id", "scope", "summary", "candidate_text", "evidence_refs", "uncertainties"],
        "required": ["type", "target_id", "scope", "summary", "candidate_text", "evidence_refs", "uncertainties"],
        "additionalProperties": False,
    }},
    "additionalProperties": False,
    "x-order": ["action", "proposals", "needs_evidence"],
    "properties": {
        "proposals": {"type": "array", "items": {"$ref": "#/$defs/Proposal"}},
        "action": {"type": "string"},
        "needs_evidence": {"type": "array", "items": {"type": "string"}},
    },
    "title": "Review",
}

LEARN_INSTRUCTIONS = (
    "Return a Review object matching the supplied schema. Use the required action and exact fields. "
    "For a new memory or skill, set target_id to the empty string; for a skill patch, use its target id. "
    "Return only the structured response."
)

class AppleFmLearnProvider:
    name = "apple-fm"
    last_model = None
    last_usage = None

    def __init__(self, model: str = "fm/system", effort: str | None = "off", *, timeout: float = DEFAULT_TIMEOUT, fm_path: str = FM_PATH):
        self.model, self.effort = model, effort
        self.timeout, self.fm_path = timeout, fm_path

    def complete(self, prompt: str) -> str:
        with tempfile.TemporaryDirectory(prefix="cos-learn-fm-") as tmp:
            schema = Path(tmp) / "review.schema.json"
            schema.write_text(json.dumps(REVIEW_SCHEMA), encoding="utf-8")
            try:
                proc = subprocess.run([self.fm_path, "respond", "--no-stream", "--schema", str(schema),
                                       "--instructions", LEARN_INSTRUCTIONS],
                    input=prompt, capture_output=True, text=True, timeout=self.timeout, check=False)
            except subprocess.TimeoutExpired:
                raise ProviderTimeout("Apple FM timeout") from None
            except OSError:
                raise ProviderError("Apple FM unavailable") from None
        if proc.returncode:
            raise ProviderError("Apple FM failed")
        try:
            result = json.loads(proc.stdout)
        except (TypeError, ValueError):
            raise ProviderError("Apple FM invalid response") from None
        if isinstance(result, dict) and isinstance(result.get("proposals"), list):
            # Apple FM schema supports strings but not nullable strings; map the instructed empty sentinel
            # back to validate_response's existing null target contract.
            for item in result["proposals"]:
                if isinstance(item, dict) and item.get("target_id") == "":
                    item["target_id"] = None
        return json.dumps(result, ensure_ascii=False, separators=(",", ":"))
