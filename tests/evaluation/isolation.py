"""Launch local evaluation processes with macOS OS-enforced deny rules."""
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
KEY = ROOT / "answer_key.json"
REPO_GIT = ROOT.parents[1] / ".git"
SANDBOX_EXEC = Path("/usr/bin/sandbox-exec")


def _sbpl_literal(path: Path) -> str:
    """Quote a resolved filesystem path as an SBPL string literal."""
    value = str(path.resolve())
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def run_isolated(command, *, timeout=60, capture_output=True, text=True):
    """Run argv under OS restrictions; never falls back to an unsandboxed launch.

    The policy denies reads of the canonical answer key and repository Git data,
    and denies all networking. It intentionally does not claim to sandbox other
    host files or make arbitrary code safe for execution.
    """
    if sys.platform != "darwin" or not SANDBOX_EXEC.is_file():
        raise RuntimeError("macOS sandbox-exec unavailable; refusing unsandboxed launch")
    if not isinstance(command, (list, tuple)) or not command or not all(
        isinstance(arg, str) for arg in command
    ):
        raise ValueError("command must be a non-empty argv sequence of strings")
    try:
        key_mode = KEY.lstat().st_mode
    except OSError as exc:
        raise RuntimeError("answer key unavailable; refusing isolated launch") from exc
    if not stat.S_ISREG(key_mode):
        raise RuntimeError("answer key is not a regular file; refusing isolated launch")
    git_dir = REPO_GIT.resolve()
    if not git_dir.is_dir():
        raise RuntimeError("repository Git directory unavailable; refusing incomplete isolation")
    profile = "\n".join((
        "(version 1)",
        "(allow default)",
        f"(deny file-read* (literal {_sbpl_literal(KEY)}))",
        f"(deny file-read* (subpath {_sbpl_literal(git_dir)}))",
        "(deny network*)",
        "",
    ))
    with tempfile.NamedTemporaryFile(mode="w", suffix=".sb", encoding="utf-8") as policy:
        policy.write(profile)
        policy.flush()
        return subprocess.run(
            [str(SANDBOX_EXEC), "-f", policy.name, *command],
            check=False,
            timeout=timeout,
            capture_output=capture_output,
            text=text,
        )
