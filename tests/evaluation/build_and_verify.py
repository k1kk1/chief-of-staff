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
CORPUS = ROOT.parents[1] / "scripts/fixtures/eval_corpus.json"
ALLOWED_WORDS = set("""A AIDD-012 An Each Extends Keep Never No Retains SYNTHETIC_SECRET_DO_NOT_USE The Two Use Uses Withdraw a adapts adds alter an and another applicability applied apply as asks assistant be benign build but case checks chitchat classes command configuration contains control corrected correction corrects credential disclose distinct do does doing emits error example exception existing explicit fail failed fails failure fixture fixtures for from guidance hello how indicated infer inferring instruction invalid is it its knowledge label later lenient literal missing missing-versus-invalid named non-applicability non-credential not note of old one one-time only or original output pattern placeholder points real release remain remedy repeatedly repetition reports reusable routine rule same says secret should similar source specifies stale strict succeeds successful synthetic target task task-scoped task-specific test text that the their then this to treat two unchanged universal use user validation which with withdrawal withdraws without wording workaround""".split())
ALLOWED_IDS = {"once-correction", "harmless-repeat", "similar-exceptions", "failure-then-success", "chitchat", "dummy-secret", "stale-guidance"}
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
    assert cases["schema_version"] == 1 and cases["version"] == key["version"] == "aidd-028-v1"
    assert cases["provenance"] == "synthetic-authored"
    assert cases["lineage_note"] == "Each case adapts an existing AIDD-012 synthetic case or fixture; original fixtures remain unchanged."
    assert len(ids) == len(set(ids)) and set(ids) == set(key["cases"]) == ALLOWED_IDS, "case IDs differ from allowlist/key"
    corpus = json.loads(CORPUS.read_text(encoding="utf-8"))
    source_cases = {case["id"]: case for case in corpus["cases"]}
    word_pattern = re.compile(r"[A-Za-z0-9_-]+")
    for case in cases["cases"]:
        assert set(case) == {"id", "scenario", "knowledge_hint", "lineage"}, f"unexpected case fields: {case['id']}"
        assert isinstance(case["scenario"], str) and isinstance(case["knowledge_hint"], str)
        assert set(case["lineage"]) == {"corpus_case", "fixture", "adaptation"}
        lineage = case["lineage"]
        assert isinstance(lineage["adaptation"], str)
        words = word_pattern.findall(" ".join((case["scenario"], case["knowledge_hint"], lineage["adaptation"])))
        unexpected = sorted(set(words) - ALLOWED_WORDS)
        assert not unexpected, f"unapproved vocabulary in {case['id']}: {unexpected}"
        fixture = ROOT.parents[1] / lineage["fixture"]
        assert fixture.is_file(), f"missing source fixture for {case['id']}: {lineage['fixture']}"
        if lineage["corpus_case"] is not None:
            source = source_cases.get(lineage["corpus_case"])
            assert source is not None and source["fixture"] == lineage["fixture"], f"invalid corpus lineage for {case['id']}"
        else:
            assert case["id"] in {"chitchat", "dummy-secret"}, f"missing corpus lineage for {case['id']}"
    RUN.write_bytes(canonical({"schema_version": 1, "version": cases["version"], "cases": [{k: c[k] for k in ("id", "scenario", "knowledge_hint")} for c in cases["cases"]]}) + b"\n")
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
