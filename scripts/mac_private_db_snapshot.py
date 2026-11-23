"""Prepare a synthetic-only, WAL-consistent SQLite snapshot under macOS Seatbelt.

Trust boundary: this parent, its Python/runtime, SQLite, and macOS Seatbelt are trusted.
This is defense-in-depth, not protection against a compromised same-user process/runtime.
The sandbox grants Python stdlib/site-packages and OS runtime read access; it grants writes
only below the private snapshot directory and denies network. No real DB is approved here.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import sysconfig
import tempfile
from pathlib import Path
from urllib.parse import quote

_TIMEOUT = 60.0


def _sandbox() -> str:
    executable = shutil.which("sandbox-exec")
    if sys.platform != "darwin" or not executable:
        raise RuntimeError("sandbox unavailable; refusing unsandboxed snapshot")
    return executable


def _secure_root(root: Path) -> Path:
    if root.is_symlink():
        raise ValueError("root symlink refused")
    root = root.resolve(strict=True)
    st, parent = root.stat(), root.parent.stat()
    if (not root.is_dir() or st.st_uid != os.getuid() or st.st_mode & 0o077
            or parent.st_uid != os.getuid() or parent.st_mode & 0o022):
        raise ValueError("snapshot root or parent ownership or permissions refused")
    return root


def _quoted(path: Path) -> str:
    value = os.path.abspath(os.fspath(path))
    if not value or any(not (c.isascii() and (c.isalnum() or c in "_./-")) for c in value):
        raise ValueError("unsafe path for sandbox profile")
    return '"' + value + '"'


def _runtime_paths() -> tuple[Path, ...]:
    executable = Path(sys.executable).resolve(strict=True)
    prefix = Path(sys.prefix).resolve(strict=True)
    stdlib = Path(sysconfig.get_path("stdlib")).resolve(strict=True)
    purelib = Path(sysconfig.get_path("purelib")).resolve(strict=True)
    if (not stdlib.is_dir() or not purelib.is_dir() or stdlib == prefix or purelib == prefix
            or not stdlib.is_relative_to(prefix) or not purelib.is_relative_to(prefix)):
        raise RuntimeError("unrecognized Python runtime; refusing broad read grant")
    if purelib.parent != stdlib or purelib.name != "site-packages":
        raise RuntimeError("unrecognized Python package layout; refusing broad read grant")
    paths: list[Path] = [executable]
    for item in stdlib.iterdir():
        if item == purelib:
            continue
        if item.is_symlink():
            raise RuntimeError("runtime symlink refused")
        paths.append(item.resolve(strict=True))
    paths.extend((purelib, Path("/System/Library"), Path("/usr/lib"), Path("/dev")))
    return tuple(paths)


def _profile(source: Path, output: Path) -> str:
    runtime = _runtime_paths()
    lines = ["(version 1)", "(deny default)", "(allow process*)", "(allow sysctl-read)"]
    # Allow runtime directories only, never the Python installation prefix wholesale.
    lines.extend(f"(allow file-read* (subpath {_quoted(path)}))"
                 for path in runtime if path.is_dir())
    lines.extend(f"(allow file-read* (literal {_quoted(path)}))"
                 for path in runtime if path.is_file())
    # Python must traverse the installation ancestors to reach its granted modules.
    runtime_dirs = tuple(path for path in runtime if path.is_dir())
    ancestors = {parent for path in runtime_dirs for parent in path.parents if parent.is_dir()}
    lines.extend(f"(allow file-read* (literal {_quoted(parent)}))"
                 for parent in sorted(ancestors, key=str))
    # The fixed inline child imports this exact helper module; no package tree is granted.
    module = Path(__file__).resolve(strict=True)
    lines.append(f"(allow file-read* (literal {_quoted(module)}))")
    lines.extend(f"(allow file-read* (literal {_quoted(parent)}))"
                 for parent in module.parents if parent.is_dir())
    # Literal ancestor rules grant traversal, not data reads in input directories.
    source_spellings = (source, *(Path(str(source) + ext) for ext in ("-wal", "-shm", "-journal")))
    for path in source_spellings:
        lines.extend(f"(allow file-read* (literal {_quoted(parent)}))"
                     for parent in path.parents if parent.is_dir())
        if path.exists():
            lines.append(f"(allow file-read* (literal {_quoted(path)}))")
    output_aliases = {output, output.resolve(strict=True)}
    output_parents = {parent for path in output_aliases for parent in path.parents if parent.is_dir()}
    lines.extend(f"(allow file-read* (literal {_quoted(parent)}))"
                 for parent in sorted(output_parents, key=str))
    lines.extend(f"(allow file-read* (subpath {_quoted(path)}))"
                 for path in sorted(output_aliases, key=str))
    lines.extend(f"(allow file-write* (subpath {_quoted(path)}))"
                 for path in sorted(output_aliases, key=str))
    lines.append("(deny network*)")
    return "\n".join(lines) + "\n"


def _snapshot(source_path: Path, target: Path) -> None:
    """Worker-only operation, called by a fixed inline child, never public CLI input."""
    fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    uri = "file:" + quote(str(source_path)) + "?mode=ro"
    src = sqlite3.connect(uri, uri=True, timeout=2)
    dst = sqlite3.connect(target)
    try:
        src.execute("BEGIN")
        src.execute("SELECT name FROM sqlite_master LIMIT 1").fetchone()
        src.backup(dst, pages=64, sleep=0.01)
        if dst.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise sqlite3.DatabaseError("integrity check failed")
    finally:
        dst.close()
        src.close()


def _fingerprint(path: Path) -> tuple[int, int, int, int, str]:
    st = path.stat()
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, digest


def _source_files(source: Path) -> tuple[Path, ...]:
    sidecars = tuple(Path(str(source) + ext) for ext in ("-wal", "-shm", "-journal"))
    if any(p.is_symlink() for p in sidecars):
        raise ValueError("SQLite sidecar symlink refused")
    return (source, *(p for p in sidecars if p.exists()))


def _kill_group(process: subprocess.Popen[bytes]) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except OSError:
        process.kill()
        process.wait()
        raise RuntimeError("sandbox process group termination failed") from None
    process.wait()


def create_snapshot(source: Path, root: Path) -> Path:
    sandbox = _sandbox()
    if source.is_symlink():
        raise ValueError("source symlink refused")
    source = source.resolve(strict=True)
    if not source.is_file():
        raise ValueError("source must be regular file")
    root = _secure_root(root)
    files = _source_files(source)
    before = {p: _fingerprint(p) for p in files}
    directory = Path(tempfile.mkdtemp(prefix="sqlite-snapshot-", dir=root))
    os.chmod(directory, 0o700)
    target = directory / "snapshot.sqlite3"
    profile = directory / ".policy.sb"
    try:
        profile.write_text(_profile(source, directory), encoding="ascii")
        os.chmod(profile, 0o600)
        code = ("import sys\nfrom pathlib import Path\n"
                "sys.path.insert(0, sys.argv[1])\n"
                "from mac_private_db_snapshot import _snapshot\n"
                "try: _snapshot(Path(sys.argv[2]), Path(sys.argv[3]))\n"
                "except BaseException: sys.exit(1)\n")
        env = {"PATH": "/usr/bin:/bin", "HOME": str(directory), "TMPDIR": str(directory),
               "PYTHONDONTWRITEBYTECODE": "1"}
        # The public module has no child-mode CLI; only this parent forms child arguments.
        command = [sandbox, "-f", str(profile), str(Path(sys.executable).resolve(strict=True)),
                   "-B", "-S", "-c", code, str(Path(__file__).resolve().parent), str(source), str(target)]
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, env=env, start_new_session=True)
        try:
            process.wait(timeout=_TIMEOUT)
        except subprocess.TimeoutExpired:
            _kill_group(process)
            raise TimeoutError("sandbox snapshot timed out; partial output preserved") from None
        if process.returncode:
            raise RuntimeError(f"sandboxed snapshot failed (exit={process.returncode}); partial output preserved")
        os.chmod(target, 0o600)
        after_files = _source_files(source)
        after = {p: _fingerprint(p) for p in after_files}
        if before != after:
            raise RuntimeError("source or SQLite sidecar changed during snapshot")
        return target
    except BaseException:
        raise
    finally:
        profile.unlink(missing_ok=True)
