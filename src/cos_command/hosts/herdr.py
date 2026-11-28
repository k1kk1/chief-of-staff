"""herdr adapter: split a pane, `agent start` a confirmed kind, then `agent prompt`.

Confirmed from `herdr --skill` (0.9.5): `pane split --current --direction right --cwd D --no-focus` returns
.result.pane.pane_id; `agent start NAME --kind K --pane P [-- native args]`; `agent prompt NAME TEXT`;
`agent read NAME --source recent-unwrapped --lines N`. The rename arguments are not confirmed, so rename refuses.
Anything that fails after the pane exists is reported as unknown: the agent may be running or the prompt delivered.
"""
from __future__ import annotations

import json
import subprocess
import uuid

from .. import agents
from . import KNOWN, UNKNOWN, HostError, LaunchFailed, LaunchRequest, Receipt, UnsupportedHost


class HerdrAdapter:
    name = "herdr"

    def __init__(self, herdr: str = "herdr"):
        self.herdr = herdr

    def start(self, request: LaunchRequest) -> Receipt:
        kind, native = agents.herdr_start_args(request.agent, request.model, request.effort)
        if request.prompt.startswith("-"):
            raise UnsupportedHost("prompt starting with '-' cannot be passed safely to herdr agent prompt")
        agent_name = request.name or f"cos-{request.agent}-{uuid.uuid4().hex[:6]}"
        split = [self.herdr, "pane", "split", "--current", "--direction", "right", "--no-focus"]
        if request.cwd:
            split += ["--cwd", str(request.cwd)]
        try:
            result = subprocess.run(split, text=True, capture_output=True)
        except OSError as exc:
            raise LaunchFailed(f"could not start herdr: {exc}", 2) from exc
        if result.returncode:
            raise LaunchFailed(f"herdr pane split exited {result.returncode}", result.returncode,
                               result.stdout, result.stderr)
        try:
            pane = json.loads(result.stdout)["result"]["pane"]["pane_id"]
        except (ValueError, KeyError, TypeError):
            raise LaunchFailed("herdr pane split returned no pane id", 1, result.stdout, result.stderr) from None

        def receipt(status, stdout="", stderr=""):
            return Receipt(host=self.name, agent=request.agent, status=status, kind="pane",
                           session=pane, handle=agent_name, stdout=stdout, stderr=stderr)

        start = [self.herdr, "agent", "start", agent_name, "--kind", kind, "--pane", pane]
        if native:
            start += ["--", *native]
        # From here on the agent may exist: never raise a retryable failure.
        for command in (start, [self.herdr, "agent", "prompt", agent_name, request.prompt]):
            try:
                step = subprocess.run(command, text=True, capture_output=True)
            except OSError:
                return receipt(UNKNOWN)
            if step.returncode:
                return receipt(UNKNOWN, step.stdout, step.stderr)
        return receipt(KNOWN, step.stdout, step.stderr)

    def read(self, receipt: Receipt, limit: int = 10) -> str:
        if not receipt.handle:
            raise HostError("receipt has no herdr agent name to read")
        proc = subprocess.run([self.herdr, "agent", "read", receipt.handle, "--source", "recent-unwrapped",
                               "--lines", str(limit)], text=True, capture_output=True)
        if proc.returncode:
            raise HostError(f"herdr agent read exited {proc.returncode}")
        return proc.stdout

    def rename(self, receipt: Receipt, label: str) -> None:
        raise UnsupportedHost("herdr rename arguments are unconfirmed; the agent name is set at start")
