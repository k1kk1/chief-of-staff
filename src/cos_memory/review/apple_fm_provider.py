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
    "type": "object", "additionalProperties": False,
    "required": ["action", "proposals", "needs_evidence"],
    "properties": {
        "action": {"type": "string"},
        "proposals": {"type": "array", "items": {"type": "object"}},
        "needs_evidence": {"type": "array"},
    },
}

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
                proc = subprocess.run([self.fm_path, "respond", "--no-stream", "--schema", str(schema)],
                    input=prompt, capture_output=True, text=True, timeout=self.timeout, check=False)
            except subprocess.TimeoutExpired:
                raise ProviderTimeout("Apple FM timeout") from None
            except OSError:
                raise ProviderError("Apple FM unavailable") from None
        if proc.returncode:
            raise ProviderError("Apple FM failed")
        try:
            json.loads(proc.stdout)
        except (TypeError, ValueError):
            raise ProviderError("Apple FM invalid response") from None
        return proc.stdout
