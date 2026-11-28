"""here adapter: run the agent's interactive CLI in the current terminal until it exits."""
from __future__ import annotations

import subprocess

from .. import agents
from . import KNOWN, HostError, LaunchFailed, LaunchRequest, Receipt


class HereAdapter:
    name = "here"

    def launch_argv(self, request: LaunchRequest) -> list[str]:
        return agents.interactive_argv(request.agent, request.model, request.effort, request.prompt)

    def start(self, request: LaunchRequest) -> Receipt:
        command = self.launch_argv(request)  # unsupported agents raise before anything runs
        try:
            result = subprocess.run(command, cwd=request.cwd)
        except OSError as exc:
            raise LaunchFailed(f"could not start {command[0]}: {exc}", 2) from exc
        if result.returncode:
            raise LaunchFailed(f"{command[0]} exited {result.returncode}", result.returncode)
        return Receipt(host=self.name, agent=request.agent, status=KNOWN, kind="terminal")

    def read(self, receipt: Receipt, limit: int = 10) -> str:
        raise HostError("here runs in this terminal; there is no separate output to read")

    def rename(self, receipt: Receipt, label: str) -> None:
        raise HostError("here has no tab to rename")
