"""毎朝の自動 learn（AIDD-052）：launchd の LaunchAgent を登録・解除し 自動実行の前処理（控えと世代管理）と状態表示を行う。

本文は扱わない。ログへは件数・終了コードだけが出る。macOS（launchd）専用。
"""

from __future__ import annotations

import json
import os
import plistlib
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from .function_select import select_function
from .config import COS_HOME_ENV, DEFAULT_HOME, ENV_HOME, Config, ConfigError, Paths, home_override
from .util import installed_script

LABEL = "dev.chief-of-staff.learn"
KEEP_BACKUPS = 7
LOG_MAX_BYTES = 1_000_000
LOG_KEEP_BYTES = 200_000
LAUNCHCTL_TIMEOUT = 20
AUTO_BACKUP_RE = re.compile(r"^auto-\d{8}T\d{6}Z\.sqlite3$")
FM_PATH = "/usr/bin/fm"
PROVIDER_COMMANDS = {"pi": "pi", "apple-fm": FM_PATH, "codex": "codex", "claude": "claude"}
DEFAULT_HOUR, DEFAULT_MINUTE, DEFAULT_LIMIT = 7, 0, 10


def plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def _default_home() -> Path:
    return Path(os.path.abspath(os.path.expanduser(DEFAULT_HOME)))


def plist_home(data: dict) -> Path:
    """plist が動かす COS Memory の home。"""
    env = data.get("EnvironmentVariables") or {}
    home = env.get("HOME") or str(Path.home())

    def expand(raw: str) -> Path:
        value = os.path.expanduser(raw)
        if raw == "~" or raw.startswith("~/"):
            value = home + raw[1:]
        return Path(os.path.abspath(value))

    override = home_override(env)
    return expand(override or DEFAULT_HOME)


def log_path(paths: Paths) -> Path:
    return paths.logs / "schedule.log"


def run_state_path(paths: Paths) -> Path:
    return paths.logs / "schedule-run.json"


def record_run(paths: Paths, exit_code: int) -> None:
    """最後の自動実行結果を一時ファイル経由で置換し、同時実行でも部分 JSON を残さない。"""
    target = run_state_path(paths)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    payload = json.dumps({"at": datetime.now(timezone.utc).isoformat(), "exit_code": exit_code},
                         separators=(",", ":")).encode("utf-8")
    fd, tmp = tempfile.mkstemp(prefix=".schedule-run.", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
            fh.write(b"\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def last_run(paths: Paths, timezone_name: str) -> str:
    try:
        data = json.loads(run_state_path(paths).read_text(encoding="utf-8"))
        at, code = data["at"], data["exit_code"]
        if not isinstance(code, int) or isinstance(code, bool):
            raise ValueError
        from zoneinfo import ZoneInfo
        when = datetime.fromisoformat(at).astimezone(ZoneInfo(timezone_name)).strftime("%Y-%m-%d %H:%M:%S %Z")
    except FileNotFoundError:
        return "自動 schedule run: 記録なし"
    except Exception:  # noqa: BLE001 不正・読めない状態ファイルを成功扱いしない
        return "自動 schedule run: 記録を読めない"
    return f"自動 schedule run: at={when} exit_code={code}"


def _domain() -> str:
    return f"gui/{os.getuid()}"


def _launchctl(*args: str) -> subprocess.CompletedProcess:
    exe = shutil.which("launchctl") or "/bin/launchctl"
    return subprocess.run([exe, *args], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=LAUNCHCTL_TIMEOUT, check=False)


def _require_macos() -> None:
    if sys.platform != "darwin":
        raise ConfigError("schedule は macOS（launchd）だけに対応する")


def validate_numbers(hour: int, minute: int, limit: int) -> None:
    if not 0 <= hour <= 23:
        raise ConfigError("--hour は 0〜23")
    if not 0 <= minute <= 59:
        raise ConfigError("--minute は 0〜59")
    if not 1 <= limit <= 50:
        raise ConfigError("--limit は 1〜50")


def _path_dirs() -> list[str]:
    seen: list[str] = []
    for d in os.environ.get("PATH", "").split(os.pathsep):
        if d and os.path.isabs(d) and os.path.isdir(d) and d not in seen:
            seen.append(d)
    return seen


def check_ready(cfg: Config, path_dirs: list[str], provider: str | None = None) -> str:
    """登録前の設定検査。足りなければ ConfigError。実行役の名前を返す。"""
    if not cfg.projects:
        raise ConfigError("許可 project が無い（memory.toml の [[projects]] を設定する）")
    provider = provider or select_function("learn", cfg).provider
    if provider in ("none", "fake") or provider not in PROVIDER_COMMANDS:
        raise ConfigError("learn の実行役（~/.cos/config.toml の [functions.learn] か memory.toml の [review]）が none / fake のままでは自動の learn は動かない（pi / codex / claude / apple-fm を設定する）")
    if provider == "apple-fm":
        if not os.path.exists(FM_PATH):
            raise ConfigError(f"Apple FM の {FM_PATH} が無い")
        return provider
    command = PROVIDER_COMMANDS[provider]
    if not shutil.which(command, path=os.pathsep.join(path_dirs)):
        raise ConfigError(f"実行役のコマンド {command} が PATH に無い")
    return provider


def build_plist(paths: Paths, path_dirs: list[str], hour: int, minute: int, limit: int) -> dict:
    script = installed_script()
    cos_home = os.path.abspath(os.path.expanduser(os.environ.get(COS_HOME_ENV) or DEFAULT_HOME))
    env = {"PATH": os.pathsep.join(path_dirs), "HOME": str(Path.home()), COS_HOME_ENV: cos_home}
    if script is None:  # 開発時（src から動く）は PYTHONPATH と python3 -m で起動する
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
    program = [script] if script else [sys.executable, "-m", "cos_memory"]
    if os.environ.get(ENV_HOME):
        env[ENV_HOME] = str(paths.home)
    log = str(log_path(paths))
    return {
        "Label": LABEL,
        "ProgramArguments": [*program, "schedule", "run", "--limit", str(limit)],
        "EnvironmentVariables": env,
        "StartCalendarInterval": {"Hour": hour, "Minute": minute},
        "StandardOutPath": log,
        "StandardErrorPath": log,
        "ProcessType": "Background",
    }


def read_own_plist(path: Path) -> dict | None:
    """自分の plist なら内容を返す。無ければ None。シンボリックリンク・自分のラベルでない・読めない場合は ConfigError。"""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise ConfigError(f"通常のファイルではないため変更しない: {path}")
    try:
        data = plistlib.loads(path.read_bytes())
    except Exception:  # noqa: BLE001
        raise ConfigError(f"自分の LaunchAgent ではないため変更しない: {path}") from None
    if not isinstance(data, dict) or data.get("Label") != LABEL:
        raise ConfigError(f"自分の LaunchAgent ではないため変更しない: {path}")
    return data


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".plist.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


RETRY_DELAY = 0.5
BOOTSTRAP_TRIES = 3


def _launchctl_quiet(*args: str) -> None:
    try:
        _launchctl(*args)
    except (OSError, subprocess.SubprocessError):
        pass


def _is_registered() -> bool:
    try:
        return _launchctl("print", f"{_domain()}/{LABEL}").returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _bootstrap(target: Path) -> tuple[bool, str]:
    """bootout の解除が非同期でも通るよう 最大 3 回 間隔 RETRY_DELAY で bootstrap する。(成否, 失敗の要約)。"""
    detail = ""
    for i in range(BOOTSTRAP_TRIES):
        if i:
            time.sleep(RETRY_DELAY)
        try:
            result = _launchctl("bootstrap", _domain(), str(target))
        except (OSError, subprocess.SubprocessError) as exc:
            detail = type(exc).__name__
            continue
        if result.returncode == 0:
            return True, ""
        lines = (result.stderr or "").strip().splitlines()[:1]
        detail = lines[0] if lines else f"exit={result.returncode}"
    return False, detail


def install(cfg: Config, paths: Paths, hour: int, minute: int, limit: int) -> Path:
    _require_macos()
    validate_numbers(hour, minute, limit)
    dirs = _path_dirs()
    check_ready(cfg, dirs)
    target = plist_path()
    previous = None
    own = read_own_plist(target)
    if own is not None:
        other = plist_home(own)
        if paths.home != _default_home() and other != paths.home:  # plist は1つだけ 別の home の登録は置き換えない
            raise ConfigError(f"別の home（{other}）の定期実行が登録済みのため置き換えない: {target}"
                              "（置き換えるならその home で cos schedule uninstall を先に実行する）")
        previous = target.read_bytes()
    if not paths.logs.exists():
        paths.logs.mkdir(parents=True, mode=0o700)
    _write_atomic(target, plistlib.dumps(build_plist(paths, dirs, hour, minute, limit)))
    was_registered = _is_registered()
    _launchctl_quiet("bootout", f"{_domain()}/{LABEL}")                # 未登録の失敗は無視
    ok, detail = _bootstrap(target)
    if not ok:
        if previous is None:
            target.unlink(missing_ok=True)
            note = ""
        else:
            _write_atomic(target, previous)
            if was_registered:
                back, _ = _bootstrap(target)
                note = "（旧ジョブは launchd へ戻した）" if back else "（旧 plist は戻したが launchd へは戻せなかった）"
            else:
                note = "（旧 plist は戻した 以前から launchd には未登録）"
        raise ConfigError("launchctl bootstrap に失敗したため元の状態へ戻した" + note + (f": {detail}" if detail else ""))
    return target


def uninstall() -> tuple[Path, bool, bool]:
    """(plist のパス, plist を削除したか, plist が有ったか)。"""
    _require_macos()
    target = plist_path()
    own = read_own_plist(target)
    try:
        _launchctl("bootout", f"{_domain()}/{LABEL}")
    except (OSError, subprocess.SubprocessError):
        pass
    if own is None:
        return target, False, False
    target.unlink()
    return target, True, True


# --- 自動実行の前処理 ---------------------------------------------------------------------------------

def prune_backups(backups: Path, keep: int = KEEP_BACKUPS) -> list[str]:
    """auto-<日時>.sqlite3 の厳密な名前の通常ファイルだけを対象に 新しい keep 個を残して削除する。"""
    names = []
    for entry in backups.iterdir():
        if not AUTO_BACKUP_RE.match(entry.name):
            continue
        try:
            if stat.S_ISREG(entry.lstat().st_mode):
                names.append(entry.name)
        except OSError:
            continue
    removed = []
    for name in sorted(names, reverse=True)[keep:]:
        try:
            (backups / name).unlink()
            removed.append(name)
        except OSError:
            pass
    return removed


def rotate_log(path: Path) -> bool:
    """1MB を超えたログの先頭を切り詰める（末尾だけ残す）。通常のファイルだけを対象にする。"""
    try:
        info = path.lstat()
    except OSError:
        return False
    if not stat.S_ISREG(info.st_mode) or info.st_size <= LOG_MAX_BYTES:
        return False
    with open(path, "r+b") as fh:
        fh.seek(-LOG_KEEP_BYTES, os.SEEK_END)
        tail = fh.read()
        nl = tail.find(b"\n")
        tail = tail[nl + 1:] if nl >= 0 else tail
        fh.seek(0)
        fh.write(tail)
        fh.truncate(len(tail))
    return True


def auto_backup_name() -> str:
    return datetime.now(timezone.utc).strftime("auto-%Y%m%dT%H%M%SZ.sqlite3")


# --- 状態 ---------------------------------------------------------------------------------------------

def last_learn(db: Path, timezone_name: str) -> str:
    """DB の learn_run と互換 learn 実行ログのうち、時刻が新しい結果を表示する。"""
    import sqlite3
    from zoneinfo import ZoneInfo
    zone = ZoneInfo(timezone_name)
    candidates = []
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
        try:
            row = conn.execute(
                "SELECT job_ref, input_tokens, output_tokens, elapsed_ms, recorded_at FROM audit_metrics "
                "WHERE job_kind='learn_run' ORDER BY metric_id DESC LIMIT 1").fetchone()
            if row:
                ref, tin, tout, ms, at = row
                timestamp = datetime.fromisoformat(at.replace("Z", "+00:00"))
                candidates.append((timestamp, f"{ref} tokens={(tin or 0) + (tout or 0)} elapsed_ms={ms or 0}"))
        finally:
            conn.close()
    except (sqlite3.Error, ValueError, TypeError):
        pass
    # write_run_log is the durable CLI result path for chat/v2 learning, including exit=0
    # runs that intentionally create no audit_metrics learn_run row.
    logs = db.parent / "logs"
    for path in logs.glob("*.log"):
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                match = re.match(r"^(\S+) command=learn exit=(-?\d+) (.*)$", line)
                if not match:
                    continue
                at, code, fields = match.groups()
                timestamp = datetime.fromisoformat(at.replace("Z", "+00:00"))
                candidates.append((timestamp, f"exit_code={code} {fields}"))
        except (OSError, ValueError):
            continue
    if not candidates:
        return "前回の learn: 記録なし"
    timestamp, detail = max(candidates, key=lambda item: item[0])
    when = timestamp.astimezone(zone).strftime("%Y-%m-%d %H:%M:%S %Z")
    return f"前回の learn: at={when} {detail}"


def _registration(result: subprocess.CompletedProcess) -> str:
    """launchctl print の結果を表示文にする。登録中の plist が この plist_path() 以外・不在なら警告する。"""
    if result.returncode != 0:
        return "登録なし"
    match = re.search(r"^\s*path = (.+?)\s*$", result.stdout or "", re.MULTILINE)
    if match is None:
        return "登録あり"
    registered = Path(match.group(1))
    if registered.resolve() != plist_path().resolve():
        return f"別の plist が登録中（path={registered}; cos schedule install で再登録が必要）"
    if not registered.exists():
        return f"登録中の plist が無い（path={registered}; cos schedule install で再登録が必要）"
    return "登録あり"


def status_lines(cfg: Config, paths: Paths) -> list[str]:
    lines = []
    try:
        own = read_own_plist(plist_path())
    except ConfigError as exc:
        own = None
        lines.append(f"schedule: plist={exc}")
    other = plist_home(own) if own is not None else None
    if other is not None and other != paths.home:  # 別の home の登録は この home の結果にしない
        lines.append(f"schedule: plist=なし（{plist_path()} は別の home {other} の登録）")
    elif own is None:
        lines.append(f"schedule: plist=なし path={plist_path()}")
    else:
        cal = own.get("StartCalendarInterval") or {}
        args = own.get("ProgramArguments") or []
        limit = args[args.index("--limit") + 1] if "--limit" in args and args.index("--limit") + 1 < len(args) else "-"
        lines.append(f"schedule: plist=あり time={int(cal.get('Hour', 0)):02d}:{int(cal.get('Minute', 0)):02d} limit={limit}")
    if other is not None and other != paths.home:
        lines.append("schedule: launchd=-（別の home の登録）")
    else:
        try:
            lines.append(f"schedule: launchd={_registration(_launchctl('print', f'{_domain()}/{LABEL}'))}")
        except (OSError, subprocess.SubprocessError):
            lines.append("schedule: launchd=確認できない")
    lines.append(last_learn(paths.db, cfg.timezone) if paths.db.exists() else "前回の learn: DB なし")
    lines.append(last_run(paths, cfg.timezone))
    return lines


def write_run_log(paths: Paths, timezone_name: str, command: str, fields: dict, exit_code: int) -> None:
    """logs/<日付>.log へ 1 行追記する。失敗してもコマンドは失敗させない。"""
    try:
        try:
            from zoneinfo import ZoneInfo
            now = datetime.now(ZoneInfo(timezone_name))
        except Exception:  # noqa: BLE001
            now = datetime.now().astimezone()
        paths.logs.mkdir(parents=True, exist_ok=True)
        detail = " ".join(f"{k}={v}" for k, v in fields.items())
        line = f"{now.isoformat(timespec='seconds')} command={command} exit={exit_code} {detail}".rstrip()
        with open(Path(paths.logs) / f"{now.strftime('%Y-%m-%d')}.log", "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass
