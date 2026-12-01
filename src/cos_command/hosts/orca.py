"""Orca adapter: `orca agent launch`, `agent read` and the tab rename commands."""
from __future__ import annotations

import json
import subprocess

from . import KNOWN, UNKNOWN, HostError, LaunchFailed, LaunchRequest, Receipt


def launch_outcome(reply) -> dict:
    """Return the outcome for both documented Orca launch envelopes."""
    result = reply.get("result", reply) if isinstance(reply, dict) else {}
    if isinstance(result, dict) and isinstance(result.get("launch"), dict):
        result = result["launch"]
    outcome = result.get("outcome") if isinstance(result, dict) else None
    return outcome if isinstance(outcome, dict) else {}


def session_id(reply) -> str:
    outcome = launch_outcome(reply)
    session = outcome.get("sessionId") or outcome.get("orcaSessionId")
    if not isinstance(session, str):
        raise KeyError("sessionId")
    return session.removeprefix("orca_session_id:")


class OrcaAdapter:
    name = "orca"

    def __init__(self, orca: str = "orca"):
        self.orca = orca

    def launch_argv(self, request: LaunchRequest) -> list[str]:
        command = [self.orca, "agent", "launch", "--agent", request.agent, *request.options]
        if request.worktree:
            command += ["--worktree", request.worktree]
        return command + ["--prompt", request.prompt, "--focus", "--json"]

    def start(self, request: LaunchRequest) -> Receipt:
        command = self.launch_argv(request)
        try:
            result = subprocess.run(command, cwd=request.cwd, text=True, capture_output=True)
        except OSError as exc:
            raise LaunchFailed(f"could not start orca: {exc}", 2) from exc
        if result.returncode:
            raise LaunchFailed(f"orca agent launch exited {result.returncode}", result.returncode,
                             result.stdout, result.stderr)
        try:
            reply = json.loads(result.stdout)
        except ValueError:
            reply = None
        outcome = launch_outcome(reply)
        try:
            session = session_id(reply)
        except KeyError:
            session = None
        handle = outcome.get("handle") or outcome.get("terminalHandle")
        known = KNOWN if session or handle else UNKNOWN
        return Receipt(host=self.name, agent=request.agent, status=known, kind=outcome.get("kind"),
                       session=session, handle=handle, reply=reply,
                       stdout=result.stdout, stderr=result.stderr)

    def read(self, receipt: Receipt, limit: int = 10) -> str:
        if not receipt.session:
            raise HostError("receipt has no session to read")
        try:
            proc = subprocess.run([self.orca, "agent", "read", receipt.session, "--limit", str(limit), "--json"],
                                  text=True, capture_output=True)
        except OSError as exc:
            raise HostError(f"could not read Orca session: {exc}") from exc
        if proc.returncode:
            raise HostError(f"orca agent read exited {proc.returncode}")
        return proc.stdout

    def rename(self, receipt: Receipt, label: str) -> None:
        """Rename exactly the launched tab; never start a replacement launch."""
        if receipt.status != KNOWN:
            raise HostError("launch result unknown; check Orca for the session before naming it")
        if receipt.kind in ("chat", "structured") and receipt.session:
            command = [self.orca, "chat", "rename", "--session", receipt.session, "--name", label, "--json"]
        elif receipt.kind in ("terminal", "terminal-agent"):
            if not receipt.handle:
                raise HostError("Orca launched a terminal but returned no handle")
            command = [self.orca, "terminal", "rename", "--terminal", receipt.handle, "--title", label, "--json"]
        else:
            raise HostError(f"unrecognized launch surface {receipt.kind!r}")
        try:
            subprocess.run(command, check=True, text=True, capture_output=True)
        except (OSError, subprocess.CalledProcessError) as exc:
            raise HostError(f"rename failed: {exc}") from exc
