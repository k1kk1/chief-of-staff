"""Host adapter contract: start, read and name a launched agent session.

start is a non-idempotent external launch: when its outcome is unknown the caller must not start again.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

KNOWN = "known"
UNKNOWN = "unknown"


class HostError(Exception):
    """A host operation failed; the message says what to check."""


class UnsupportedHost(HostError):
    """The host or agent combination is not supported (or not yet verified); nothing was started."""


class LaunchFailed(HostError):
    """The host reported a failed launch (or never started); a user-initiated retry is safe."""

    def __init__(self, message: str, returncode: int = 1, stdout: str = "", stderr: str = ""):
        super().__init__(message)
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


@dataclass(frozen=True)
class LaunchRequest:
    """Host-neutral launch request; options are agent selection flags already resolved by config."""
    agent: str
    prompt: str
    options: tuple[str, ...] = ()
    worktree: str | None = None
    cwd: Path | None = None
    model: str | None = None  # used by hosts that build native agent arguments (herdr/here/background)
    effort: str | None = None
    name: str | None = None  # herdr agent name
    output: Path | None = None  # background output file


@dataclass(frozen=True)
class Receipt:
    host: str
    agent: str
    status: str  # KNOWN or UNKNOWN
    kind: str | None = None  # host surface, e.g. chat or terminal
    session: str | None = None
    handle: str | None = None
    reply: object = None  # raw launch reply, kept for compatibility callers
    stdout: str = ""
    stderr: str = ""


class HostAdapter(Protocol):
    name: str

    def start(self, request: LaunchRequest) -> Receipt: ...
    def read(self, receipt: Receipt, limit: int = 10) -> str: ...
    def rename(self, receipt: Receipt, label: str) -> None: ...


def get_adapter(host: str) -> HostAdapter:
    if host == "orca":
        from .orca import OrcaAdapter
        return OrcaAdapter()
    if host == "herdr":
        from .herdr import HerdrAdapter
        return HerdrAdapter()
    if host == "here":
        from .here import HereAdapter
        return HereAdapter()
    if host == "background":
        from .background import BackgroundAdapter
        return BackgroundAdapter()
    raise HostError(f"host {host!r} has no adapter yet")
