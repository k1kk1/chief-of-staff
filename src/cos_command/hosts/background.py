"""background adapter: one-shot agent run detached from the terminal, output kept in a file."""
from __future__ import annotations

import subprocess
from pathlib import Path

from .. import agents
from . import KNOWN, HostError, LaunchFailed, LaunchRequest, Receipt

# `"$@"` runs the agent; its exit status lands next to the output so read() can report it.
_WRAPPER = '"$@"; echo $? > "$0.exit"'


class BackgroundAdapter:
    name = "background"

    def launch_argv(self, request: LaunchRequest) -> list[str]:
        if request.output is None:
            raise LaunchFailed("background launch needs an output file path")
        agent = agents.oneshot_argv(request.agent, request.model, request.effort, request.prompt)
        return ["/bin/sh", "-c", _WRAPPER, str(request.output), *agent]

    def start(self, request: LaunchRequest) -> Receipt:
        command = self.launch_argv(request)
        output = Path(request.output)
        try:
            output.parent.mkdir(parents=True, exist_ok=True)
            with open(output, "wb") as sink:
                proc = subprocess.Popen(command, cwd=request.cwd, stdin=subprocess.DEVNULL, stdout=sink,
                                        stderr=subprocess.STDOUT, start_new_session=True)
        except OSError as exc:
            raise LaunchFailed(f"could not start background agent: {exc}", 2) from exc
        return Receipt(host=self.name, agent=request.agent, status=KNOWN, kind="background",
                       session=str(proc.pid), handle=str(output))

    def read(self, receipt: Receipt, limit: int = 10) -> str:
        if not receipt.handle:
            raise HostError("receipt has no output file to read")
        try:
            text = Path(receipt.handle).read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            raise HostError(f"could not read {receipt.handle}: {exc}") from exc
        try:
            code = Path(receipt.handle + ".exit").read_text(encoding="utf-8").strip()
        except OSError:
            code = None
        status = "running" if code is None else f"exit {code}"
        return f"[{status}]\n{text}"

    def rename(self, receipt: Receipt, label: str) -> None:
        raise HostError("background runs have no tab to rename")
