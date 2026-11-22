"""合成 fixture 専用の単一会話 macOS sandbox E2E 試験。実データ用ではない。"""
from __future__ import annotations

import hashlib
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INGEST = Path(__file__).with_name("mac_single_session_ingest.py")
FIXTURE = ROOT / "tests" / "fixtures" / "codex_basic.jsonl"
FIXTURE_SHA256 = "85444374e8979b481d64c060478297a97c8c280d0ab0c86b0a4d844f5e30beb9"


def _sandbox_exec() -> str:
    path = shutil.which("sandbox-exec")
    if not path:
        raise RuntimeError("sandbox-exec unavailable; refusing unsandboxed execution")
    return path


def _profile(write_root: Path, read_paths: tuple[Path, ...], *, read_files: tuple[Path, ...] = (), allow_network: bool = False) -> str:
    def quoted(path: Path) -> str:
        return '"' + str(path.resolve()).replace('\\', '\\\\').replace('"', '\\"') + '"'
    # sandbox-exec requires literal directory traversal rights for every parent
    # of an allowed subpath; these rules allow listing only those exact ancestors.
    traversal_paths = (*read_paths, write_root)
    allowed_roots = {p.resolve() for p in read_paths}
    parents = {parent for path in traversal_paths for parent in (path.resolve(), *path.resolve().parents)
               if parent.is_dir() and parent not in allowed_roots and parent != write_root.resolve()}
    traversal = [f"(allow file-read* (literal {quoted(p)}))" for p in sorted(parents, key=str)]
    descendants = [f"(allow file-read* (subpath {quoted(p)}))" for p in read_paths]
    traversal.append(f"(allow file-read* (subpath {quoted(write_root)}))")
    exact_files = [f"(allow file-read* (literal {quoted(p)}))" for p in read_files]
    reads = "\n".join([*traversal, *descendants, *exact_files])
    network = "(allow network*)" if allow_network else "(deny network*)"
    return f'(version 1)\n(deny default)\n(allow process*)\n(allow sysctl-read)\n{reads}\n(allow file-write* (subpath {quoted(write_root)}))\n{network}\n'


def _python() -> str:
    return str(Path(sys.executable).resolve())


def _run(sandbox: str, profile: Path, args: list[str], tmp: Path) -> subprocess.CompletedProcess:
    tmp = tmp.resolve()
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp), "TMPDIR": str(tmp), "PYTHONPATH": str(ROOT / "src"), "PYTHONDONTWRITEBYTECODE": "1"}
    command = [_python() if arg == sys.executable else arg for arg in args]
    return subprocess.run([sandbox, "-f", str(profile), *command], capture_output=True, text=True, timeout=40, env=env)


def _read_paths() -> tuple[Path, ...]:
    # Python runtime and app code only; not the user's home or conversation stores.
    return (Path(_python()), Path(sys.prefix).resolve(), Path("/System/Library"), Path("/usr/lib"), Path("/dev"), ROOT / "src", INGEST, FIXTURE)


def _probe(sandbox: str, profile: Path, tmp: Path, code: str, *args: str) -> subprocess.CompletedProcess:
    return _run(sandbox, profile, [_python(), "-B", "-c", code, *args], tmp)


def run_trial() -> str:
    if sys.platform != "darwin":
        raise RuntimeError("macOS sandbox requires Darwin; refusing to claim verification")
    sandbox = _sandbox_exec()
    if hashlib.sha256(FIXTURE.read_bytes()).hexdigest() != FIXTURE_SHA256:
        raise RuntimeError("bundled synthetic fixture hash mismatch; refusing execution")
    with tempfile.TemporaryDirectory(prefix="mac-single-sandbox-") as dirname:
        work = Path(dirname).resolve()
        # Only run the repository's fixed, hash-checked synthetic fixture entry point.
        profile_path = work / "deny.sb"
        db = work / "isolated.sqlite3"
        profile_path.write_text(_profile(work, _read_paths(), read_files=(db,)), encoding="utf-8")
        result = _run(sandbox, profile_path, [_python(), "-B", str(INGEST), str(FIXTURE), str(db)], work)
        if result.returncode or not db.is_file() or db.stat().st_size == 0:
            # These diagnostics contain only fixed synthetic-fixture execution output.
            detail = (result.stderr or result.stdout).strip() or "no child diagnostics captured"
            raise RuntimeError(f"sandboxed synthetic single ingest failed closed (returncode={result.returncode}; {detail})")
        # Reject a synthetic mixed-session input before DB creation, then separately
        # prove the valid fixed fixture cannot overwrite the existing DB.
        other = work / "mixed.jsonl"
        other.write_text('{"type":"session_meta","payload":{"id":"one"}}\n'
                         '{"type":"session_meta","payload":{"id":"two"}}\n', encoding="utf-8")
        rejected_db = work / "rejected.sqlite3"
        rejected = _run(sandbox, profile_path, [_python(), "-B", str(INGEST), str(other), str(rejected_db)], work)
        if rejected.returncode == 0 or rejected_db.exists():
            raise RuntimeError("mixed-session input was accepted or created a database")
        before = db.read_bytes()
        refused = _run(sandbox, profile_path, [_python(), "-B", str(INGEST), str(FIXTURE), str(db)], work)
        if refused.returncode == 0 or db.read_bytes() != before:
            raise RuntimeError("existing database was accepted or modified")
        outside = work.parent / (work.name + "-outside")
        write = _probe(sandbox, profile_path, work, "from pathlib import Path; Path(%r).write_text('x')" % str(outside))
        if write.returncode == 0 or outside.exists():
            outside.unlink(missing_ok=True)
            raise RuntimeError("sandbox allowed write outside its output directory")
        read = _probe(sandbox, profile_path, work, "from pathlib import Path; Path('/etc/hosts').read_bytes()")
        if read.returncode == 0:
            raise RuntimeError("sandbox allowed an unapproved read")
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0)); listener.listen(2); listener.settimeout(4)
        port = listener.getsockname()[1]
        accepted: list[bytes] = []
        def accept_once() -> None:
            try:
                conn, _ = listener.accept()
                with conn: accepted.append(conn.recv(1))
            except OSError: pass
        code = "import socket,sys; s=socket.create_connection(('127.0.0.1',int(sys.argv[1])),timeout=2); s.sendall(b'x'); s.close()"
        # Positive control on the host, then network-allow sandbox control, then deny profile.
        host = subprocess.run([_python(), "-B", "-c", code, str(port)], capture_output=True, timeout=4)
        t = threading.Thread(target=accept_once, daemon=True); t.start(); t.join(4)
        if host.returncode or accepted != [b"x"]:
            listener.close(); raise RuntimeError("localhost host positive control failed")
        allow_path = work / "allow.sb"
        allow_path.write_text(_profile(work, _read_paths(), read_files=(db,), allow_network=True), encoding="utf-8")
        t = threading.Thread(target=accept_once, daemon=True); t.start()
        allowed = _probe(sandbox, allow_path, work, code, str(port)); t.join(4)
        if allowed.returncode or accepted != [b"x", b"x"]:
            listener.close(); raise RuntimeError("sandbox localhost allow-network control failed")
        blocked_code = "import socket,sys; s=socket.socket(); s.settimeout(2)\ntry: s.connect(('127.0.0.1',int(sys.argv[1])))\nexcept OSError: sys.exit(0)\nelse: sys.exit(9)\nfinally: s.close()"
        blocked = _probe(sandbox, profile_path, work, blocked_code, str(port)); listener.close()
        if blocked.returncode:
            raise RuntimeError("deny-network localhost control failed")
        if not db.is_file() or db.read_bytes() != before:
            raise RuntimeError("database changed during probes")
        return "synthetic single ingest succeeded; mixed-session input rejected; existing DB preserved; outside read/write denied; localhost host and allow-network controls succeeded; deny-network blocked"


def main() -> int:
    try:
        print(run_trial())
        return 0
    except Exception as exc:
        print(f"FAIL CLOSED: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

if __name__ == "__main__":
    raise SystemExit(main())
