"""`cos setup`: orchestrator config, then Memory init, resumable after a partial failure.

Each stage is idempotent: an existing COS config is kept (never replaced; --force is not offered here) and
Memory init keeps its config, key and DB. A failed stage stops the run and names itself, so running
`cos setup` again continues from there. PATH placement is not done (location undecided, design §12).
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

from cos_command import functions as function_choice
from cos_orchestrator import config as agent_config


def _stage_failed(name: str, code: int) -> int:
    print(f"setup: stage '{name}' failed (exit {code}); fix it and run `cos setup` again "
          "(finished stages are kept)", file=sys.stderr)
    return code if isinstance(code, int) and code else 1


def main(argv: list[str] | None = None, *, prog: str = "cos setup") -> int:
    parser = argparse.ArgumentParser(prog=prog,
                                     description="Create the COS config (kept if present) and initialise Memory")
    parser.add_argument("--agent", help="default agent ID")
    parser.add_argument("--model", help="model for the default agent")
    parser.add_argument("--effort", help="reasoning effort for the default agent (needs a model)")
    parser.add_argument("--common-agent", help="agent for every function that can run it ([functions.default])")
    for name in function_choice.FUNCTIONS:
        flag = name.replace("_", "-")
        for key in ("agent", "model", "effort"):
            parser.add_argument(f"--{flag}-{key}", dest=f"{name}_{key}", help=f"{key} for the {name} function")
    parser.add_argument("--config", type=Path, help="config path (default: $COS_HOME/config.toml)")
    parser.add_argument("--yes", action="store_true", help="do not ask; use flags and defaults")
    args = parser.parse_args(argv)

    path = args.config or agent_config.config_path()
    if path.exists():
        print(f"setup: config kept {path}")
    else:
        from cos_orchestrator import setup as orchestrator_setup
        forwarded = ["--config", str(path)]
        for flag in ("agent", "model", "effort"):
            if getattr(args, flag):
                forwarded += [f"--{flag}", getattr(args, flag)]
        if args.common_agent:
            forwarded += ["--common-agent", args.common_agent]
        for name in function_choice.FUNCTIONS:
            for key in ("agent", "model", "effort"):
                if getattr(args, f"{name}_{key}"):
                    forwarded += [f"--{name.replace('_', '-')}-{key}", getattr(args, f"{name}_{key}")]
        if args.yes:
            forwarded.append("--yes")
        try:
            code = orchestrator_setup.main(forwarded)
        except SystemExit as exc:  # the legacy parser exits on invalid input
            code = exc.code if isinstance(exc.code, int) else 1
        if code:
            return _stage_failed("config", code)

    from cos_memory import cli as memory
    code = memory.main(["init"])
    if code:
        return _stage_failed("memory-init", code)
    print("setup: done")
    return 0
