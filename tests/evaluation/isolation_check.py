#!/usr/bin/env python3
"""Run the local persona stub through the same launcher used by evaluations."""
import sys
from pathlib import Path

from isolation import run_isolated

ROOT = Path(__file__).resolve().parent


def main():
    result = run_isolated([
        sys.executable,
        str(ROOT / "stub_persona.py"),
        str(ROOT / "run_input.json"),
    ])
    if result.returncode:
        sys.stderr.write(result.stderr)
        raise SystemExit("FAIL: isolated target failed; no unsandboxed fallback")
    print(result.stdout.strip())


if __name__ == "__main__":
    main()
