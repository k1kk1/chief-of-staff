"""合成 fixture 専用 macOS sandbox 試行。実データ安全性や知識生成を証明しない。"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import socket
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INGEST = Path(__file__).with_name("mac_single_session_trial.py")
FIXTURE = ROOT / "tests" / "fixtures" / "codex_basic.jsonl"


def _sandbox_exec() -> str:
    import shutil
    path = shutil.which("sandbox-exec")
    if not path:
        raise RuntimeError("sandbox-exec is unavailable; refusing unsandboxed execution")
    return path


def _profile(work: Path, *, allow_network: bool = False) -> str:
    escaped = str(work).replace("\\", "\\\\").replace('"', '\\"')
    network_rule = "(allow network*)" if allow_network else "(deny network*)"
    return f'(version 1)\n(deny default)\n(allow process*)\n(allow sysctl-read)\n(allow file-read*)\n(allow file-write* (subpath "{escaped}"))\n{network_rule}\n'


def _run(sandbox: str, profile: Path, *args: str, tmpdir: Path) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["TMPDIR"] = str(tmpdir)
    return subprocess.run([sandbox, "-f", str(profile), *args], capture_output=True, text=True, timeout=30, env=env)


def run_trial() -> str:
    if sys.platform != "darwin":
        raise RuntimeError("macOS sandbox-exec trial requires Darwin; refusing to claim verification")
    sandbox = _sandbox_exec()
    with tempfile.TemporaryDirectory(prefix="mac-sandbox-trial-") as tmp:
        work = Path(tmp).resolve()
        profile = work / "profile.sb"
        profile.write_text(_profile(work), encoding="utf-8")
        db = work / "isolated.sqlite3"
        ingest = _run(sandbox, profile, sys.executable, str(INGEST), str(FIXTURE), str(db), tmpdir=work)
        if ingest.returncode or not db.is_file():
            raise RuntimeError(f"synthetic ingest failed closed: {ingest.stderr.strip()}")
        # Establish a live loopback listener; an unsandboxed control must connect before testing denial.
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(2)
        listener.settimeout(5)
        port = listener.getsockname()[1]
        accepted = []
        def accept_one() -> None:
            try:
                conn, _ = listener.accept()
                with conn:
                    accepted.append(conn.recv(1))
            except OSError:
                pass
        thread = threading.Thread(target=accept_one, daemon=True)
        thread.start()
        connect_probe = "import socket,sys; s=socket.create_connection(('127.0.0.1', int(sys.argv[1])), timeout=2); s.sendall(b'x'); s.close()"
        control = subprocess.run([sys.executable, "-c", connect_probe, str(port)], capture_output=True, text=True, timeout=5)
        thread.join(timeout=5)
        if control.returncode or accepted != [b"x"]:
            listener.close()
            raise RuntimeError("unsandboxed localhost positive control failed; network denial is unproven")
        # Negative control: the identical live endpoint must be reachable under an allow-network profile.
        allow_profile = work / "allow-network.sb"
        allow_profile.write_text(_profile(work, allow_network=True), encoding="utf-8")
        allowed = _run(sandbox, allow_profile, sys.executable, "-c", connect_probe, str(port), tmpdir=work)
        thread = threading.Thread(target=accept_one, daemon=True)
        thread.start()
        if allowed.returncode:
            listener.close()
            raise RuntimeError("sandbox allow-network negative control failed")
        thread.join(timeout=5)
        if accepted != [b"x", b"x"]:
            listener.close()
            raise RuntimeError("sandbox allow-network negative control did not reach listener")
        # A second identical connection attempt under the deny-network profile must fail.
        blocked_probe = "import socket,sys; s=socket.socket(); s.settimeout(2)\ntry: s.connect(('127.0.0.1', int(sys.argv[1])))\nexcept OSError: sys.exit(0)\nelse: sys.exit(7)\nfinally: s.close()"
        blocked = _run(sandbox, profile, sys.executable, "-c", blocked_probe, str(port), tmpdir=work)
        listener.close()
        if blocked.returncode:
            raise RuntimeError("sandbox denied-network probe failed or live localhost connection succeeded")
        denied = work.parent / (work.name + "-outside-write-probe")
        write_probe = "from pathlib import Path; Path(%r).write_text('x')" % str(denied)
        write = _run(sandbox, profile, sys.executable, "-c", write_probe, tmpdir=work)
        if write.returncode == 0 or denied.exists():
            denied.unlink(missing_ok=True)
            raise RuntimeError("sandbox allowed write outside the trial directory")
        if not db.is_file() or db.stat().st_size == 0:
            raise RuntimeError("isolated database verification failed")
        return f"synthetic ingest: {ingest.stdout.strip()}; live localhost unsandboxed and allow-network controls connected; deny-network localhost connection blocked; outside write denied; isolated DB present"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    try:
        print(run_trial())
    except Exception as exc:
        print(f"FAIL CLOSED: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
