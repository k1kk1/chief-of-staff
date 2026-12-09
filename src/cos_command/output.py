"""Shared result and error output for `cos project`, `cos task` and `cos start --print --json`.

With --json, stdout carries exactly one JSON object, on success and on failure alike:
{"schema": "cos.<kind>/1", "ok": true, ...} or
{"schema": "cos.error/1", "ok": false, "error": {"code", "message", "hint"}, "exit": N}.
Without --json, results are human lines on stdout and errors go to stderr (not part of the contract).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

OK, FAILED, USAGE, LOCKED, CONFLICT = 0, 1, 2, 3, 4
EXIT = {"usage": USAGE, "not_found": USAGE, "unsupported_agent": USAGE, "io": FAILED,
        "locked": LOCKED, "conflict": CONFLICT, "dirty": CONFLICT}


class CommandError(Exception):
    """A failure with its error code; `extra` adds fields next to `error` in the JSON envelope."""

    def __init__(self, code: str, message: str, hint: str | None = None, extra: dict | None = None):
        super().__init__(message)
        if code not in EXIT:
            raise ValueError(f"unknown error code {code!r}")
        self.code, self.message, self.hint, self.extra = code, message, hint, extra or {}

    @property
    def exit(self) -> int:
        return EXIT[self.code]


class Parser(argparse.ArgumentParser):
    """argparse that raises CommandError("usage") instead of exiting, so --json can report it."""

    def error(self, message):  # noqa: D401 - argparse hook
        raise CommandError("usage", message, hint=f"{self.prog} --help")


def emit(schema: str, payload: dict, *, as_json: bool, human: str | None = None) -> int:
    if as_json:
        print(json.dumps({"schema": schema, "ok": True, **payload}, ensure_ascii=False, indent=2))
    elif human:
        print(human)
    return OK


def fail(error: CommandError, *, as_json: bool, prog: str) -> int:
    if as_json:
        body = {"code": error.code, "message": error.message, "hint": error.hint}
        print(json.dumps({"schema": "cos.error/1", "ok": False, "error": body, **error.extra, "exit": error.exit},
                         ensure_ascii=False, indent=2))
    else:
        print(f"{prog}: {error.message}" + (f"（{error.hint}）" if error.hint else ""), file=sys.stderr)
    return error.exit


def read_texts(paths) -> list[str]:
    """The files a caller adds to a first prompt, in order."""
    return [Path(path).read_text(encoding="utf-8") for path in paths or []]


def wants_json(argv) -> bool:
    return "--json" in list(argv or [])
