#!/usr/bin/env python3
"""Deterministically build the persona input and verify the separated key."""
import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
INPUT = ROOT / "cases.json"
KEY = ROOT / "answer_key.json"
RUN = ROOT / "run_input.json"
MANIFEST = ROOT / "frozen.json"
SECRET_PATTERNS = (
    re.compile(r"(?i)\b(?:api[_-]?key|password|token)\s*[:=]\s*[^\s,;]+"),
    re.compile(r"\bsk-[A-Za-z0-9]{12,}\b"),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    cases = json.loads(INPUT.read_text(encoding="utf-8"))
    key = json.loads(KEY.read_text(encoding="utf-8"))
    ids = [case["id"] for case in cases["cases"]]
    assert len(ids) == len(set(ids)) and set(ids) == set(key["cases"]), "input/key case IDs differ"
    RUN.write_bytes(canonical({"schema_version": 1, "version": cases["version"], "cases": cases["cases"]}) + b"\n")
    run_text = RUN.read_text(encoding="utf-8")
    for pattern in SECRET_PATTERNS:
        assert not pattern.search(run_text), f"secret-like string matched: {pattern.pattern}"
    # The persona payload is structurally allowlisted: only the case fields and values
    # originating in cases.json are serialized; the key is never read into the payload.
    run = json.loads(run_text)
    assert set(run) == {"schema_version", "version", "cases"}
    assert all(set(case) == {"id", "scenario", "knowledge_hint"} for case in run["cases"])
    manifest = {
        "version": key["version"],
        "answer_key_sha256": digest(KEY),
        "run_input_sha256": digest(RUN),
        "boundary_note": "Files are separate, but share repository/Git permissions; this is not OS-level access control.",
    }
    if MANIFEST.exists():
        previous = json.loads(MANIFEST.read_text(encoding="utf-8"))
        assert previous["version"] == manifest["version"], "frozen key version changed"
        assert previous["answer_key_sha256"] == manifest["answer_key_sha256"], "frozen answer key changed"
        assert previous["run_input_sha256"] == manifest["run_input_sha256"], "run input is not reproducible"
    else:
        MANIFEST.write_bytes(canonical(manifest) + b"\n")
    assert digest(KEY) == manifest["answer_key_sha256"]
    print(f"PASS cases={len(ids)} run_input_sha256={manifest['run_input_sha256']} answer_key_sha256={manifest['answer_key_sha256']}")
    print("LIMIT: secret-pattern checks are heuristic and shared repository permissions do not hide the answer key.")


if __name__ == "__main__":
    main()
