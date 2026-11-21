#!/usr/bin/env python3
"""Verify the local persona stub runs under an OS-enforced macOS sandbox."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
KEY = ROOT / "answer_key.json"
RUN = ROOT / "run_input.json"


def main():
    if sys.platform != "darwin":
        raise SystemExit("FAIL: sandbox-exec isolation is only implemented for macOS")
    sandbox = Path("/usr/bin/sandbox-exec")
    if not sandbox.is_file():
        raise SystemExit("FAIL: sandbox-exec unavailable; refusing unsandboxed run")
    key = KEY.resolve()
    gitdir = (ROOT.parents[1] / ".git").resolve()
    # The stub receives only the run input path. OS policy denies answer-key and
    # Git-object reads and all network access; inability to install the profile fails closed.
    profile = f'''(version 1)
(allow default)
(deny file-read* (literal "{key}"))
(deny file-read* (subpath "{gitdir}"))
(deny network*)
'''
    code = (
        "import json,pathlib; "
        f"x=json.loads(pathlib.Path({str(RUN)!r}).read_text()); "
        "assert len(x['cases']) == 7; "
        f"exec(\"try: pathlib.Path({str(key)!r}).read_bytes(); "
        "raise AssertionError('answer key readable')\\n"
        "except PermissionError: pass\"); "
        "import socket,errno; s=socket.socket(); "
        "exec(\"try: s.connect(('127.0.0.1',9)); "
        "raise AssertionError('network connect unexpectedly permitted')\\n"
        "except PermissionError as e: assert e.errno == errno.EPERM\"); "
        "print('PASS stub read run input; OS denied answer-key and network access')"
    )
    with tempfile.NamedTemporaryFile(mode="w", suffix=".sb", encoding="utf-8") as f:
        f.write(profile)
        f.flush()
        result = subprocess.run(
            [str(sandbox), "-f", f.name, sys.executable, "-c", code],
            check=False,
            capture_output=True,
            text=True,
        )
    if result.returncode:
        sys.stderr.write(result.stderr)
        raise SystemExit("FAIL: isolated stub did not pass; fail-closed")
    print(result.stdout.strip())


if __name__ == "__main__":
    main()
