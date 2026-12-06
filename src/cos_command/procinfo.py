"""Read-only facts about one OS process (macOS libproc / sysctl): uid, parent, name, start time, cwd, argv.

Used by `cos start --attach` to identify a resumed agent process by (pid, start time in µs), which a reused
pid never repeats. Three outcomes are kept apart and never guessed:

- a ``ProcInfo``: the process exists and belongs to this user;
- ``ProcessGone``: the kernel says no such process (ESRCH) or it is a zombie, so it has ended;
- ``Unverifiable``: anything else (another user's process, an unsupported OS, an unexpected error).
  Callers treat it as "may still be alive" (fail closed), never as ended.
"""
from __future__ import annotations

from dataclasses import dataclass
import ctypes
import errno
import os
import sys


class ProcessGone(LookupError):
    """The process does not exist any more (or is a zombie)."""


class Unverifiable(RuntimeError):
    """The process could not be checked; its liveness is unknown."""


@dataclass(frozen=True)
class ProcInfo:
    pid: int
    ppid: int
    uid: int
    comm: str
    start_us: int
    cwd: str | None
    argv: tuple[str, ...] | None
    path: str | None = None  # executable path (proc_pidpath)


SUPPORTED = sys.platform == "darwin"
_PROC_PIDTBSDINFO = 3
_PROC_PIDVNODEPATHINFO = 9
_SZOMB = 5
_MAXPATHLEN = 1024
_VNODE_INFO_SIZE = 152  # struct vnode_info; the cwd path follows it in struct vnode_info_path
_VNODEPATHINFO_SIZE = 2 * (_VNODE_INFO_SIZE + _MAXPATHLEN)
_CTL_KERN, _KERN_PROCARGS2 = 1, 49


class _BsdInfo(ctypes.Structure):  # <sys/proc_info.h> struct proc_bsdinfo (136 bytes)
    _fields_ = [("pbi_flags", ctypes.c_uint32), ("pbi_status", ctypes.c_uint32), ("pbi_xstatus", ctypes.c_uint32),
                ("pbi_pid", ctypes.c_uint32), ("pbi_ppid", ctypes.c_uint32), ("pbi_uid", ctypes.c_uint32),
                ("pbi_gid", ctypes.c_uint32), ("pbi_ruid", ctypes.c_uint32), ("pbi_rgid", ctypes.c_uint32),
                ("pbi_svuid", ctypes.c_uint32), ("pbi_svgid", ctypes.c_uint32), ("rfu_1", ctypes.c_uint32),
                ("pbi_comm", ctypes.c_char * 16), ("pbi_name", ctypes.c_char * 32), ("pbi_nfiles", ctypes.c_uint32),
                ("pbi_pgid", ctypes.c_uint32), ("pbi_pjobc", ctypes.c_uint32), ("e_tdev", ctypes.c_uint32),
                ("e_tpgid", ctypes.c_uint32), ("pbi_nice", ctypes.c_int32), ("pbi_start_tvsec", ctypes.c_uint64),
                ("pbi_start_tvusec", ctypes.c_uint64)]


_libs: tuple | None = None


def _load():
    global _libs
    if not SUPPORTED:
        raise Unverifiable(f"process inspection is not supported on {sys.platform} (macOS only)")
    if _libs is None:
        if ctypes.sizeof(_BsdInfo) != 136:
            raise Unverifiable("unexpected struct proc_bsdinfo layout")
        try:
            _libs = (ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True),
                     ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True))
        except OSError as exc:
            raise Unverifiable(f"libproc is not available ({exc})") from None
    return _libs


def _bsdinfo(pid: int) -> _BsdInfo:
    libproc, _ = _load()
    if pid <= 0:
        raise ProcessGone(pid)
    info = _BsdInfo()
    ctypes.set_errno(0)
    size = libproc.proc_pidinfo(ctypes.c_int(pid), _PROC_PIDTBSDINFO, ctypes.c_uint64(0),
                                ctypes.byref(info), ctypes.sizeof(info))
    if size == ctypes.sizeof(info):
        if info.pbi_pid != pid:
            raise Unverifiable(f"pid {pid}: kernel returned pid {info.pbi_pid}")
        if info.pbi_status == _SZOMB:
            raise ProcessGone(pid)
        return info
    code = ctypes.get_errno()
    if code == errno.ESRCH:
        raise ProcessGone(pid)
    if code == errno.EPERM:
        raise Unverifiable(f"pid {pid} belongs to another user or is protected")
    raise Unverifiable(f"pid {pid}: proc_pidinfo failed ({os.strerror(code) if code else 'short read'})")


def _cwd(pid: int) -> str | None:
    libproc, _ = _load()
    buffer = ctypes.create_string_buffer(_VNODEPATHINFO_SIZE)
    size = libproc.proc_pidinfo(ctypes.c_int(pid), _PROC_PIDVNODEPATHINFO, ctypes.c_uint64(0), buffer,
                                _VNODEPATHINFO_SIZE)
    if size != _VNODEPATHINFO_SIZE:
        return None
    raw = buffer.raw[_VNODE_INFO_SIZE:_VNODE_INFO_SIZE + _MAXPATHLEN].split(b"\0", 1)[0]
    return raw.decode("utf-8", "surrogateescape") or None


def _path(pid: int) -> str | None:
    libproc, _ = _load()
    buffer = ctypes.create_string_buffer(4 * _MAXPATHLEN)
    size = libproc.proc_pidpath(ctypes.c_int(pid), buffer, ctypes.c_uint32(len(buffer)))
    return buffer.value.decode("utf-8", "surrogateescape") if size > 0 else None


def list_pids() -> list[int]:
    """Every pid on the system (other users' included; callers inspect only their own). Raises Unverifiable."""
    libproc, _ = _load()
    count = libproc.proc_listallpids(None, 0)
    if count <= 0:
        raise Unverifiable("proc_listallpids failed")
    buffer = (ctypes.c_int * (count + 256))()
    count = libproc.proc_listallpids(buffer, ctypes.sizeof(buffer))
    if count <= 0:
        raise Unverifiable("proc_listallpids failed")
    return [buffer[index] for index in range(min(count, len(buffer))) if buffer[index] > 0]


def _argv(pid: int) -> tuple[str, ...] | None:
    """argv from sysctl KERN_PROCARGS2 ([argc][exec path][padding][argv...][env...]); None when unreadable.
    The environment part is never decoded or kept."""
    _, libc = _load()
    mib = (ctypes.c_int * 3)(_CTL_KERN, _KERN_PROCARGS2, pid)
    size = ctypes.c_size_t(0)
    if libc.sysctl(mib, 3, None, ctypes.byref(size), None, ctypes.c_size_t(0)) != 0 or size.value < 4:
        return None
    buffer = ctypes.create_string_buffer(size.value)
    if libc.sysctl(mib, 3, buffer, ctypes.byref(size), None, ctypes.c_size_t(0)) != 0:
        return None
    raw = buffer.raw[:size.value]
    argc = int.from_bytes(raw[:4], sys.byteorder)
    rest = raw[4:]
    end = rest.find(b"\0")
    if end < 0:
        return None
    rest = rest[end:].lstrip(b"\0")
    parts = rest.split(b"\0", argc)[:argc]
    del raw, rest, buffer
    if len(parts) < argc:
        return None
    return tuple(part.decode("utf-8", "surrogateescape") for part in parts)


def inspect(pid: int) -> ProcInfo:
    """Facts about pid; raises ProcessGone or Unverifiable."""
    info = _bsdinfo(pid)
    start_us = info.pbi_start_tvsec * 1_000_000 + info.pbi_start_tvusec
    comm = info.pbi_comm.decode("utf-8", "replace")
    # KERN_PROCARGS2 also returns the environment (possibly secrets), so argv is read only where the name alone
    # cannot tell the agent (node scripts such as Pi); it is parsed for argv and the buffer is discarded.
    cwd, path = _cwd(pid), _path(pid)
    argv = _argv(pid) if comm == "node" else None
    again = _bsdinfo(pid)  # the cwd/argv reads raced nothing: same process before and after
    if again.pbi_start_tvsec * 1_000_000 + again.pbi_start_tvusec != start_us:
        raise ProcessGone(pid)
    return ProcInfo(pid=pid, ppid=info.pbi_ppid, uid=info.pbi_uid, comm=comm, start_us=start_us, cwd=cwd, argv=argv,
                    path=path)


def start_time(pid: int) -> tuple[int, int]:
    """(uid, start time in µs) of pid; raises ProcessGone or Unverifiable."""
    info = _bsdinfo(pid)
    return info.pbi_uid, info.pbi_start_tvsec * 1_000_000 + info.pbi_start_tvusec


def alive(pid: int, start_us: int, *, uid: int | None = None) -> bool | None:
    """True: that exact process still runs. False: it ended (or the pid now names a newer process).
    None: unknown (fail closed)."""
    try:
        owner, started = start_time(pid)
    except ProcessGone:
        return False
    except Unverifiable:
        return None
    if started != start_us:
        return False  # the pid was reused by a process started at another time
    if uid is not None and owner != uid:
        return None
    return True
