"""実データ候補向け単一入力 ingest。sandbox-exec がない環境では実行しない。

隔離は macOS Seatbelt の子プロセスに適用する。親プロセスと同一ユーザーの
別プロセス、root/OS 権限者、sandbox-exec の実装上の欠陥は防護対象外。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import sysconfig
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INGEST = Path(__file__).with_name("mac_single_session_ingest.py")


def _sandbox_exec() -> str:
    executable = shutil.which("sandbox-exec")
    if sys.platform != "darwin" or not executable:
        raise RuntimeError("macOS sandbox unavailable; refusing unsandboxed execution")
    return executable


def _quote(path: Path) -> str:
    return '"' + str(path.resolve()).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _runtime_paths() -> tuple[Path, ...]:
    """Allow interpreter executable and individual stdlib entries, never prefix subtree."""
    executable = Path(sys.executable).resolve(strict=True)
    prefix = Path(sys.prefix).resolve(strict=True)
    stdlib = Path(sysconfig.get_path("stdlib")).resolve(strict=True)
    if not stdlib.is_dir() or stdlib == prefix or not stdlib.is_relative_to(prefix):
        raise RuntimeError("unrecognized Python runtime layout; refusing broad read grant")
    site_packages = Path(sysconfig.get_path("purelib")).resolve(strict=True)
    if site_packages.parent != stdlib or site_packages.name != "site-packages":
        raise RuntimeError("unrecognized Python package layout; refusing broad read grant")
    paths = [executable]
    for child in stdlib.iterdir():
        if child.resolve() == site_packages:
            continue
        if child.is_symlink():
            raise RuntimeError("symlink in Python standard library; refusing read grant")
        paths.append(child.resolve(strict=True))
    return tuple(paths)


def _profile(source: Path, output: Path) -> str:
    # Grant the executable and individual stdlib entries, not all of sys.prefix.
    # App source and OS runtime reads are separate explicit roots.
    runtime = (*_runtime_paths(), Path("/System/Library"), Path("/usr/lib"),
               Path("/dev"), ROOT / "src", INGEST)
    traversal_paths = (*runtime, source, output)
    allowed_roots = {p.resolve() for p in runtime}
    parents = {parent for path in traversal_paths
               for parent in (path.resolve(), *path.resolve().parents)
               if parent.is_dir() and parent not in allowed_roots and parent != output.resolve()}
    traversal = "\n".join(f"(allow file-read* (literal {_quote(p)}))"
                           for p in sorted(parents, key=str))
    descendants = "\n".join(f"(allow file-read* (subpath {_quote(p)}))"
                             for p in runtime if p.is_dir())
    exact = "\n".join(f"(allow file-read* (literal {_quote(p)}))"
                       for p in runtime if p.is_file())
    return (f'(version 1)\n(deny default)\n(allow process*)\n(allow sysctl-read)\n'
            f'{traversal}\n{descendants}\n{exact}\n'
            f'(allow file-read* (literal {_quote(source)}))\n'
            f'(allow file-read* (subpath {_quote(output)}))\n'
            f'(allow file-write* (subpath {_quote(output)}))\n(deny network*)\n')


def ingest_private(source: Path, database: Path) -> str:
    sandbox = _sandbox_exec()  # fail closed before touching source
    if source.is_symlink():
        raise ValueError("input symlinks are not accepted")
    source = source.resolve(strict=True)
    if not source.is_file():
        raise ValueError("input must be one regular file")
    database = database.absolute()
    if database.parent.is_symlink():
        raise ValueError("output directory symlinks are not accepted")
    output = database.parent.resolve()
    database = output / database.name
    # Require a dedicated, already-existing, empty output directory. Never create or
    # write alongside user files; the DB path is created exclusively downstream.
    if not output.is_dir() or any(output.iterdir()):
        raise ValueError("output must be a new empty dedicated directory")
    with tempfile.TemporaryDirectory(prefix="private-ingest-profile-") as profile_dir:
        profile = Path(profile_dir) / "private.sb"
        profile.write_text(_profile(source, output), encoding="utf-8")
        env = {"PATH": os.environ.get("PATH", ""), "HOME": str(output), "TMPDIR": str(output),
               "PYTHONPATH": str(ROOT / "src"), "PYTHONDONTWRITEBYTECODE": "1"}
        command = [sandbox, "-f", str(profile), str(Path(sys.executable).resolve()), "-B", "-S",
                   str(INGEST), str(source), str(database)]
        result = subprocess.run(command, capture_output=True, text=True, timeout=120, env=env)
        if result.returncode:
            # Never surface child diagnostics: they can contain private paths or data.
            raise RuntimeError(f"sandboxed ingest failed (exit={result.returncode}); details suppressed")
        return "private single-file ingest completed in dedicated isolated DB; child output suppressed"


def main() -> int:
    if len(sys.argv) != 3:
        print("usage: mac_private_session_ingest.py SOURCE_JSONL NEW_EMPTY_DIR/DATABASE.sqlite", file=sys.stderr)
        return 2
    try:
        print(ingest_private(Path(sys.argv[1]), Path(sys.argv[2])))
        return 0
    except Exception as exc:
        print(f"FAIL CLOSED: {type(exc).__name__}; input not accepted; details suppressed", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
