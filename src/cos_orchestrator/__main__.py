"""`python3 -m cos_orchestrator start|status`."""
from __future__ import annotations

import sys


def main(argv: list[str] | None = None, *, public: bool = False) -> int:
    argv = sys.argv[1:] if argv is None else argv
    commands = ("start", "status")
    if not argv or argv[0] not in commands:
        print(f"usage: python3 -m cos_orchestrator {{{','.join(commands)}}} [--help]", file=sys.stderr)
        return 2
    command, rest = argv[0], argv[1:]
    if command == "start":
        from .start import main as run
        return run(rest, prog="cos start" if public else "cos_orchestrator start")
    from .status import main as run
    return run(rest)


if __name__ == "__main__":
    sys.exit(main())
