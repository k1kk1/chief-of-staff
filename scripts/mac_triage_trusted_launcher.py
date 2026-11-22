"""Synthetic-database triage through a trusted macOS sandbox launcher.

Trust boundary: the caller and this explicit parent launcher construct the fixed profile;
macOS Seatbelt enforces it. Direct child invocation is not a security boundary. The OS,
Python runtime, and same-user processes that can alter launcher/runtime files are trusted.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import sqlite3
import subprocess
import sys
import sysconfig
import tempfile
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent


def _quote(path: Path) -> str:
    value = str(path.resolve())
    if not value or any(not (char.isascii() and (char.isalnum() or char in "_./-")) for char in value):
        raise ValueError("unsafe sandbox path")
    return '"' + value + '"'


def _profile(source: Path, config: Path, output: Path) -> str:
    """Fixed policy assembled by the trusted parent, never by the sandbox child."""
    prefix = Path(sys.prefix).resolve(strict=True)
    stdlib = Path(sysconfig.get_path("stdlib")).resolve(strict=True)
    purelib = Path(sysconfig.get_path("purelib")).resolve(strict=True)
    if not stdlib.is_relative_to(prefix) or not purelib.is_relative_to(prefix):
        raise RuntimeError("unrecognized Python runtime")
    reads = [stdlib, purelib, ROOT / "src", Path("/System/Library"), Path("/usr/lib"), Path("/dev")]
    lines = ["(version 1)", "(deny default)", "(allow process*)", "(allow sysctl-read)"]
    for directory in reads:
        if directory.is_dir():
            lines.append(f"(allow file-read* (subpath {_quote(directory)}))")
    targets = (Path(sys.executable).resolve(strict=True), Path(__file__).resolve(), source, config)
    parents = {parent for target in targets for parent in target.resolve().parents}
    for parent in sorted(parents, key=str):
        lines.append(f"(allow file-read* (literal {_quote(parent)}))")
    for path in targets:
        lines.append(f"(allow file-read* (literal {_quote(path)}))")
    for suffix in ("-wal", "-shm", "-journal"):
        lines.append(f'(allow file-read* (literal {_quote(Path(str(source) + suffix))}))')
    lines += [f"(allow file-read* (subpath {_quote(output)}))",
              f"(allow file-write* (subpath {_quote(output)}))",
              f'(allow file-write* (literal {_quote(Path(str(source) + "-shm"))}))',
              "(deny network*)"]
    return "\n".join(lines) + "\n"


def _child(source: Path, config: Path, output: Path) -> None:
    sys.path.insert(0, str(ROOT / "src"))
    from ai_companion.config import load_config
    from ai_companion.store.digests import triage_events
    target = output / "triage.sqlite3"
    destination = sqlite3.connect(target)
    try:
        uri = "file:" + quote(str(source.resolve())) + "?mode=ro"
        origin = sqlite3.connect(uri, uri=True, timeout=5)
        try:
            origin.backup(destination, pages=128, sleep=0.01)
        finally:
            origin.close()
        destination.row_factory = sqlite3.Row
        cfg = load_config(config)
        triage_events(destination, cfg.projects)
        if destination.execute("SELECT 1 FROM digests WHERE project_id='global' LIMIT 1").fetchone():
            raise RuntimeError("global scope forbidden")
    finally:
        destination.close()


_FIXTURE = ROOT / "tests" / "fixtures" / "codex_basic.jsonl"
_FIXTURE_SHA256 = "85444374e8979b481d64c060478297a97c8c280d0ab0c86b0a4d844f5e30beb9"


def run(output: Path, timeout: float = 60) -> str:
    if sys.platform != "darwin":
        raise RuntimeError("macOS sandbox unavailable; refusing unsandboxed execution")
    sandbox = shutil.which("sandbox-exec")
    if not sandbox:
        raise RuntimeError("sandbox-exec unavailable")
    if output.is_symlink():
        raise ValueError("invalid output path")
    output = output.resolve(strict=True)
    if not output.is_dir() or any(output.iterdir()):
        raise ValueError("output must be a new empty directory")
    if _FIXTURE.is_symlink() or hashlib.sha256(_FIXTURE.read_bytes()).hexdigest() != _FIXTURE_SHA256:
        raise ValueError("approved synthetic fixture mismatch")
    # Caller supplies no input path: construct a fresh DB only from the pinned fixture.
    input_dir = Path(tempfile.mkdtemp(prefix="triage-synthetic-", dir=output.parent)).resolve()
    source, config = input_dir / "synthetic.sqlite3", input_dir / "synthetic.toml"
    from scripts.mac_single_session_trial import ingest_one
    ingest_one(_FIXTURE, source)
    writer = sqlite3.connect(source)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("CREATE TABLE wal_marker (value TEXT NOT NULL)")
    writer.execute("INSERT INTO wal_marker VALUES ('committed synthetic WAL')")
    writer.commit()
    config.write_text('[general]\ntimezone = "UTC"\n\n[[projects]]\nid = "trial-project"\npaths = ["/home/user/dir1"]\nscope = "project"\n\n[sources.codex]\nenabled = false\nroot = "/synthetic/codex"\nglobs = ["**/*.jsonl"]\n\n[sources.claude_code]\nenabled = false\nroot = "/synthetic/claude"\nglobs = ["**/*.jsonl"]\n\n[herdr]\nenabled = false\ncommand = "herdr"\n', encoding="utf-8")
    profile = output.parent / (".triage-" + output.name + ".sb")
    try:
        profile.write_text(_profile(source, config, output), encoding="utf-8")
        env = {"PATH": os.environ.get("PATH", ""), "HOME": str(output), "TMPDIR": str(output),
               "PYTHONDONTWRITEBYTECODE": "1"}
        command = [sandbox, "-f", str(profile), str(Path(sys.executable).resolve()), "-B", "-S",
                   str(Path(__file__).resolve()), "--child", str(source), str(config), str(output)]
        try:
            result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, timeout=timeout, env=env)
        except (subprocess.TimeoutExpired, OSError):
            raise RuntimeError("sandbox child failed closed") from None
        if result.returncode:
            raise RuntimeError("sandbox child failed closed")
        if not (output / "triage.sqlite3").is_file():
            raise RuntimeError("sandbox output missing")
    except BaseException:
        # Partial output is not a successful result; retain it for forensic inspection.
        raise
    finally:
        profile.unlink(missing_ok=True)
        writer.close()
        shutil.rmtree(input_dir, ignore_errors=True)
    return "synthetic triage completed; child output suppressed"


def main() -> int:
    if len(sys.argv) == 5 and sys.argv[1] == "--child":
        try:
            _child(Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]))
            return 0
        except BaseException:
            return 1
    if len(sys.argv) != 2:
        return 2
    try:
        print(run(Path(sys.argv[1])))
        return 0
    except BaseException:
        print("FAIL CLOSED: sandbox triage failed; details suppressed", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
