"""`python3 -m cos_orchestrator setup|start|delegate|collect|verify`."""
from __future__ import annotations

import sys


def main(argv: list[str] | None = None, *, public: bool = False) -> int:
    argv = sys.argv[1:] if argv is None else argv
    commands = ("setup", "start")
    retired = {
        "delegate": "task-brief スキル＋パックの起動ルールで依頼・起動する",
        "collect": "~/.cos/tasks/<task>/returns/ の返却ファイルを読む",
        "verify": "task-brief の完了条件と返却を照合する",
    }
    if argv and argv[0] in retired:
        print(f"cos_orchestrator {argv[0]}: 廃止。代わりは {retired[argv[0]]}。旧処理は実行しない", file=sys.stderr)
        return 2
    if not argv or argv[0] not in commands:
        print(f"usage: python3 -m cos_orchestrator {{{','.join(commands)}}} [--help]", file=sys.stderr)
        return 2
    command, rest = argv[0], argv[1:]
    if command == "setup":
        from .setup import main as run
    elif command == "start":
        from .start import main as run
    elif command == "delegate":
        from .delegate import main as delegate
        return delegate(rest, prog="cos delegate" if public else "cos_orchestrator delegate")
    else:
        from .pi_task_return import main as task_return
        return task_return(argv, prog_prefix="cos " if public else "cos_orchestrator ")
    if public and command in ("setup", "start"):
        return run(rest, prog=f"cos {command}")
    return run(rest)


if __name__ == "__main__":
    sys.exit(main())
