"""Deterministic Drain-style aggregation for unstructured tool-result lines."""

from __future__ import annotations

import hashlib
import re
from collections import OrderedDict
from collections.abc import Iterable, Mapping
from typing import Any

_NUMBER = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")
_HEX = re.compile(r"^(?:0x)?[0-9a-fA-F]{8,}$")
_DATE = re.compile(r"^(?:\d{4}-\d{2}-\d{2}(?:[Tt ][0-9:.+-]+[Zz]?)?|\d{4}/\d{2}/\d{2})$")
_PATH = re.compile(r"^(?:/|~/|\.?\.?/|[A-Za-z]:[\\/]).+")
_ERROR_CODE = re.compile(r"^[A-Z]+[-_]?\d+$")
_EXCEPTION = re.compile(r"^[A-Za-z_]\w*(?:Error|Exception)$")


def _normalize_word(word: str) -> str:
    if _NUMBER.fullmatch(word) or _HEX.fullmatch(word) or _DATE.fullmatch(word) or _PATH.fullmatch(word):
        return "<*>"
    return word


def _protected(words: tuple[str, ...], error_signature: str | None) -> tuple[str, ...]:
    values = [f"exception:{word}" for word in words if _EXCEPTION.fullmatch(word)]
    values.extend(f"error_code:{word}" for word in words if _ERROR_CODE.fullmatch(word))
    if error_signature is not None:
        values.append(f"error_signature:{error_signature}")
    return tuple(sorted(set(values)))


def _similarity(left: tuple[str, ...], right: tuple[str, ...]) -> float:
    if not left or not right:
        return 1.0 if not left and not right else 0.0
    width = max(len(left), len(right))
    matches = sum(a == b or a == "<*>" or b == "<*>" for a, b in zip(left, right))
    return matches / width


def _template_id(signature: str, protected: tuple[str, ...]) -> str:
    source = signature + "\0" + "\0".join(protected)
    return "template:" + hashlib.sha256(source.encode("utf-8")).hexdigest()[:16]


def _signature(tokens: tuple[str, ...], protected: tuple[str, ...]) -> str:
    signature = " ".join(tokens)
    if not protected:
        return signature
    # log_templates.signature is UNIQUE. Include a safe discriminator so two
    # protected variants with identical visible line patterns remain storable.
    digest = hashlib.sha256("\0".join(protected).encode("utf-8")).hexdigest()
    return f"{signature} <protected:sha256={digest}>"


def aggregate_tool_results(tool_results: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Aggregate payload mappings from ``tool_result`` events.

    Each mapping has a ``body`` string and may have ``error_signature``. Event
    wrappers (which have a ``kind`` field) are rejected: event JSONL is outside
    the template contract. Results map directly to the ``log_templates`` fields.
    """
    leaves: OrderedDict[tuple[int, str, str], list[dict[str, Any]]] = OrderedDict()
    for result in tool_results:
        if not isinstance(result, Mapping) or "kind" in result:
            raise ValueError("pass tool_result payloads, not event records")
        body = result.get("body")
        if not isinstance(body, str):
            continue
        raw_signature = result.get("error_signature")
        error_signature = raw_signature if isinstance(raw_signature, str) else None
        for line in body.splitlines():
            raw_words = tuple(line.split())
            if not raw_words:
                continue
            words = tuple(_normalize_word(word) for word in raw_words)
            protected = _protected(raw_words, error_signature)
            key = (len(words), words[0], words[1] if len(words) > 1 else "")
            bucket = leaves.setdefault(key, [])
            match = next((item for item in bucket
                          if item["protected_key"] == protected
                          and _similarity(item["tokens"], words) >= 0.5), None)
            if match is None:
                bucket.append({
                    "tokens": words,
                    "occurrences": 1,
                    "example_safe": " ".join(words),
                    "protected": set(protected),
                    "protected_key": protected,
                })
                continue
            match["occurrences"] += 1
            match["tokens"] = tuple(
                old if old == new else "<*>"
                for old, new in zip(match["tokens"], words)
            )
            match["protected"].update(protected)

    output: list[dict[str, Any]] = []
    for bucket in leaves.values():
        for item in bucket:
            signature = _signature(item["tokens"], item["protected_key"])
            variants = sorted(item["protected"])
            output.append({
                "template_id": _template_id(signature, item["protected_key"]),
                "signature": signature,
                "example_safe": item["example_safe"],
                "occurrences": item["occurrences"],
                "protected_variants": variants,
            })
    return output
