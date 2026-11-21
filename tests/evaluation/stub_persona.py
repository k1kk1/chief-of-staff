"""Offline test persona used only to verify the isolation launcher."""
import errno
import json
import os
import socket
import sys
import tempfile
from pathlib import Path

from isolation import KEY, REPO_GIT


def main(input_path):
    payload = json.loads(Path(input_path).read_text(encoding="utf-8"))
    assert len(payload["cases"]) == 7
    protected_paths = [KEY.resolve(), (REPO_GIT / "config").resolve()]
    with tempfile.TemporaryDirectory() as temp_dir:
        alias = Path(temp_dir) / "key-alias"
        alias.symlink_to(KEY.resolve())
        protected_paths.append(alias)
        try:
            os.link(KEY.resolve(), Path(temp_dir) / "key-hardlink")
        except PermissionError:
            pass
        else:
            raise AssertionError("hard link to answer key unexpectedly permitted")
        for protected in protected_paths:
            try:
                protected.read_bytes()
            except PermissionError:
                continue
            raise AssertionError(f"protected read unexpectedly allowed: {protected}")
    sock = socket.socket()
    try:
        sock.connect(("127.0.0.1", 9))
    except PermissionError as exc:
        assert exc.errno == errno.EPERM, exc
    else:
        raise AssertionError("network connect unexpectedly allowed")
    finally:
        sock.close()
    print("PASS: input read; answer key/Git/network denied")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: stub_persona.py RUN_INPUT")
    main(sys.argv[1])
