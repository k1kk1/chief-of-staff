"""Compatibility entry: `delegate` with Pi as the agent unless --agent says otherwise."""
from __future__ import annotations

import sys

from .delegate import main as _delegate


def main(argv: list[str] | None = None) -> int:
    return _delegate(argv, prog="cos_orchestrator.pi_delegate", agent="pi")


if __name__ == "__main__":
    sys.exit(main())
