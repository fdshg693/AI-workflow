"""systemd のユーザーインスタンス（``systemctl --user``）で時刻トリガーのタイマーを管理する。"""

from __future__ import annotations

import hashlib
import os
import re
import stat
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from tempfile import NamedTemporaryFile

from ..config import TimerJob
from . import Change, Registered

UNIT_PREFIX = "automation-timer-"
SCHEDULED_ENV = "AUTOMATION_TIMER_SCHEDULED"
"""起動元を示す環境変数。起動引数は管理形式として照合するので、引数を足すと既存の登録がエラーになる。"""
_RUN_ARGS = ("-I", "-m", "automation.cli", "timer", "run", "--")
_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
_WEEKDAYS = ("SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT")
_UNIT_FILE = re.compile(rf"{re.escape(UNIT_PREFIX)}[0-9a-f]{{64}}\.(service|timer)")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_TOKEN = r'"(?:[^"\\%$\x00-\x1f\x7f]|\\\\|\\"|%%|\$\$)*"'
_EXEC_START = re.compile(rf"ExecStart=({_TOKEN}(?: {_TOKEN})*)")
_UNESCAPE = re.compile(r'\\(\\|")|%(%)|\$(\$)')
_PROPERTIES = "LoadState,ActiveState,UnitFileState,FragmentPath,NeedDaemonReload"
# systemd の時間は usec の uint64。USEC_INFINITY（2**64 - 1）は「無限」の意味になる。
_MAX_INTERVAL_MINUTES = (2**64 - 2) // 60_000_000
_SYSTEMCTL_TIMEOUT = 10.0
# stop は実行中のジョブの終了を待つ。既定の TimeoutStopSec=90s より長く待つ。
_STOP_TIMEOUT = 120.0


class SystemdError(RuntimeError):
    """登録状態が不明、またはユーザーユニットを変更できなかった。"""


def unit_name(name: str) -> str:
    """``.service`` と ``.timer`` に共通の、接尾辞を除いたユニット名。"""
    return UNIT_PREFIX + hashlib.sha256(name.encode("utf-8")).hexdigest()


def _quote(arg: str) -> str:
    escaped = arg.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$")
    return f'"{escaped}"'


def _parse_exec_start(line: str) -> list[str] | None:
    match = _EXEC_START.fullmatch(line)
    if match is None:
        return None
    return [
        _UNESCAPE.sub(lambda m: m.group(1) or m.group(2) or m.group(3), token[1:-1])
        for token in re.findall(_TOKEN, match.group(1))
    ]


def _exec_argv(contents: str) -> list[str]:
    lines = [line for line in contents.split("\n") if line.startswith("ExecStart=")]
    argv = _parse_exec_start(lines[0]) if len(lines) == 1 else None
    if argv is None:
        raise ValueError("ExecStart= が管理形式と一致しません")
    return argv


def build_units(job: TimerJob, config: Path) -> tuple[str, str]:
    """``.service`` と ``.timer`` の内容を作り、引数と時刻指定を検証する。"""
    try:
        if _CONTROL.search(job.name):
            raise ValueError("ジョブ名に改行・制御文字は使えません")
        argv = [str(Path(sys.executable).absolute()), *_RUN_ARGS, str(config.resolve()), job.name]
        if any(_CONTROL.search(arg) for arg in argv):
            raise ValueError("起動引数に改行・制御文字があります")
        exec_start = "ExecStart=" + " ".join(_quote(arg) for arg in argv)
        service = (
            f"[Service]\nType=oneshot\nEnvironment=PATH={_PATH}\n"
            f"Environment={SCHEDULED_ENV}=1\n{exec_start}\n"
        )
        # quote と escape で引数が変わる場合も書き込み前に拒否する。
        if _exec_argv(service) != argv:
            raise ValueError("ExecStart= で元の値を保持できません")

        schedule = job.schedule
        if schedule.type == "interval":
            if not 0 < schedule.minutes <= _MAX_INTERVAL_MINUTES:
                raise ValueError(
                    f"interval は 1〜{_MAX_INTERVAL_MINUTES} 分の範囲で指定してください"
                )
            trigger = f"OnActiveSec={schedule.minutes}min\nOnUnitActiveSec={schedule.minutes}min\n"
        else:
            days = ""
            if schedule.type == "weekly":
                selected = {day.upper() for day in schedule.days}
                days = ",".join(d.title() for d in _WEEKDAYS if d in selected) + " "
            trigger = f"OnCalendar={days}*-*-* {schedule.time}:00\nPersistent=true\n"
        timer = f"[Timer]\n{trigger}AccuracySec=1s\n\n[Install]\nWantedBy=timers.target\n"
    except (ValueError, OSError, RuntimeError) as exc:
        raise SystemdError(f"{job.name!r}: ユニットファイルを生成できません: {exc}") from exc
    return service, timer


def _read_text(path: Path) -> str:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("通常ファイルが必要です")
        return stream.read().decode("utf-8")


def _read_service(path: Path) -> tuple[str, str]:
    """管理形式の ``.service`` を検証し、ジョブ名と内容を返す。"""
    try:
        contents = _read_text(path)
        argv = _exec_argv(contents)
        if (
            len(argv) != len(_RUN_ARGS) + 3
            or tuple(argv[1:-2]) != _RUN_ARGS
            or not PurePosixPath(argv[0]).is_absolute()
            or not PurePosixPath(argv[-2]).is_absolute()
        ):
            raise ValueError("ExecStart= の起動引数が管理形式と一致しません")
        name = argv[-1]
        if (
            not name.strip()
            or "/" in name
            or "\\" in name
            or path.name != f"{unit_name(name)}.service"
        ):
            raise ValueError("ファイル名とジョブ名が一致しません")
    except (OSError, ValueError) as exc:
        raise SystemdError(f"{path.name}: 管理ユニットを確認できません: {exc}") from exc
    return name, contents


def _parse_show(output: str, count: int) -> list[dict[str, str]]:
    blocks = output.rstrip("\n").split("\n\n")
    if len(blocks) != count:
        raise SystemdError("systemctl show の出力を解釈できません")
    return [dict(line.partition("=")[::2] for line in block.split("\n")) for block in blocks]


class SystemdUserTimers:
    """1 件の失敗で止め、途中まで適用した状態（``.service`` だけ・reload 前など）は次の同期で修復する。"""

    continue_on_error = False

    def __init__(self, home: Path | None = None) -> None:
        if os.geteuid() == 0:
            raise SystemdError("root では実行できません。ジョブを動かすユーザーで実行してください")
        home = Path.home() if home is None else home
        # ユーザーマネージャーの環境に XDG_CONFIG_HOME は無いので、置き場所は固定。
        self.directory = home / ".config" / "systemd" / "user"
        self.stamp_dir = home / ".local" / "share" / "systemd" / "timers"
        self.lock_path = home / ".local" / "state" / "automation" / "timer-sync.lock"
        if _CONTROL.search(str(self.directory)):
            raise SystemdError("ユニットの置き場所のパスに改行・制御文字があります")
        self._check_manager()

    def definition(self, job: TimerJob, config: Path) -> tuple[str, str]:
        return build_units(job, config)

    @contextmanager
    def lock(self) -> Iterator[None]:
        import fcntl

        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise SystemdError("同期ロックには通常ファイルが必要です")
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def registrations(self) -> dict[str, Registered]:
        """検証できたユニットファイルと、タイマーが有効かどうかを返す。"""
        try:
            entries = sorted(path.name for path in self.directory.iterdir())
        except FileNotFoundError:
            entries = []
        units: dict[str, set[str]] = {}
        for entry in entries:
            if not entry.startswith(UNIT_PREFIX):
                continue
            match = _UNIT_FILE.fullmatch(entry)
            if match is None:
                raise SystemdError(f"{entry}: 管理ユニットの名前の形式と一致しません")
            units.setdefault(entry.rsplit(".", 1)[0], set()).add(match.group(1))
        installed = {}
        for unit, suffixes in units.items():
            if "service" not in suffixes:
                raise SystemdError(f"{unit}.timer: 対応する .service がありません")
            name, service = _read_service(self.directory / f"{unit}.service")
            timer = None
            if "timer" in suffixes:
                try:
                    timer = _read_text(self.directory / f"{unit}.timer")
                except (OSError, ValueError) as exc:
                    raise SystemdError(
                        f"{unit}.timer: 管理ユニットを確認できません: {exc}"
                    ) from exc
            status = "loaded" if timer is not None and self._is_active(unit) else "unloaded"
            installed[name] = Registered(status, (service, timer))
        return installed

    def check_new(self, name: str) -> None:
        """ほかの置き場所から読み込まれた同名ユニットがあれば拒否する。"""
        unit = unit_name(name)
        for suffix, state in zip(("timer", "service"), self._show(unit), strict=False):
            if state.get("LoadState") != "not-found" and state.get("FragmentPath") not in (
                "",
                str(self.directory / f"{unit}.{suffix}"),
            ):
                raise SystemdError(
                    f"{name!r}: 管理外の同名ユニット {unit}.{suffix} が読み込まれています "
                    f"({state.get('LoadState')}, {state.get('FragmentPath')})"
                )

    def apply(self, change: Change, definition: object | None, current: Registered | None) -> None:
        action, name = change.action, change.name
        unit = unit_name(name)
        service_path = self.directory / f"{unit}.service"
        timer_path = self.directory / f"{unit}.timer"
        try:
            if definition is None:
                self._delete(unit, service_path, timer_path)
                return
            service, timer = definition
            old_service, old_timer = (None, None) if current is None else current.definition
            if action == "update":
                self._stop(unit)
            self.directory.mkdir(parents=True, exist_ok=True)
            if old_service != service:
                self._write(service_path, service, replace=old_service is not None)
            if old_timer != timer:
                self._write(timer_path, timer, replace=old_timer is not None)
            self._systemctl("daemon-reload")
            for suffix, state in zip(("timer", "service"), self._show(unit), strict=False):
                expected = str(self.directory / f"{unit}.{suffix}")
                if state.get("FragmentPath") != expected:
                    raise SystemdError(
                        f"{unit}.{suffix} が置いたファイル以外から読み込まれています "
                        f"({state.get('FragmentPath')})"
                    )
            self._systemctl("enable", "--now", f"{unit}.timer")
        except (OSError, SystemdError) as exc:
            raise SystemdError(f"{name!r} の {action} に失敗しました: {exc}") from exc

    def _delete(self, unit: str, service_path: Path, timer_path: Path) -> None:
        if timer_path.exists():
            self._stop(unit)
        else:
            self._systemctl("stop", f"{unit}.service", timeout=_STOP_TIMEOUT)
        timer_path.unlink(missing_ok=True)
        service_path.unlink()
        # 状態ファイルが残ると、同じ名前で作り直したときに Persistent=true ですぐ追い実行される。
        (self.stamp_dir / f"stamp-{unit}.timer").unlink(missing_ok=True)
        self._systemctl("daemon-reload")
        self._systemctl("reset-failed", f"{unit}.service", check=False)

    def _stop(self, unit: str) -> None:
        # disable --now はタイマーを止めるだけで、実行中の .service は止まらない。
        self._systemctl("disable", "--now", f"{unit}.timer")
        self._systemctl("stop", f"{unit}.service", timeout=_STOP_TIMEOUT)

    def _is_active(self, unit: str) -> bool:
        timer, service = self._show(unit)
        for suffix, state in (("timer", timer), ("service", service)):
            fragment = state.get("FragmentPath")
            expected = str(self.directory / f"{unit}.{suffix}")
            if fragment not in ("", expected) and state.get("NeedDaemonReload") == "no":
                raise SystemdError(
                    f"{unit}.{suffix} が置いたファイル以外から読み込まれています ({fragment})"
                )
            if (
                state.get("LoadState") != "loaded"
                or state.get("NeedDaemonReload") != "no"
                or fragment != expected
            ):
                return False
        # .service の ActiveState は実行中なら activating、止めた後は failed になるので見ない。
        return timer.get("UnitFileState") == "enabled" and timer.get("ActiveState") == "active"

    def _show(self, unit: str) -> list[dict[str, str]]:
        result = self._systemctl("show", f"{unit}.timer", f"{unit}.service", "-p", _PROPERTIES)
        return _parse_show(result.stdout, 2)

    def _check_manager(self) -> None:
        try:
            result = subprocess.run(
                ["systemctl", "--user", "show", "-p", "Version"],
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=_SYSTEMCTL_TIMEOUT,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            detail = f"systemctl を実行できません: {exc}"
        else:
            if result.returncode == 0 and result.stdout.startswith("Version="):
                return
            detail = result.stderr.strip() or f"終了コード {result.returncode}"
        raise SystemdError(
            f"systemd のユーザーインスタンスに接続できません ({detail})。"
            "systemd が動いている Linux で、ログインしたユーザーとして実行してください。"
            "WSL では /etc/wsl.conf の [boot] に systemd=true を書き、"
            "wsl --shutdown のあと起動し直してください"
        )

    @staticmethod
    def _write(path: Path, contents: str, *, replace: bool) -> None:
        stream = NamedTemporaryFile(dir=path.parent, prefix=".tmp-", delete=False)
        temporary = Path(stream.name)
        try:
            with stream:
                stream.write(contents.encode("utf-8"))
            if replace:
                temporary.replace(path)
            else:
                os.link(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    @staticmethod
    def _systemctl(
        *args: str, check: bool = True, timeout: float = _SYSTEMCTL_TIMEOUT
    ) -> subprocess.CompletedProcess[str]:
        command = " ".join(args)
        try:
            result = subprocess.run(
                ["systemctl", "--user", *args],
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise SystemdError(f"systemctl --user {command} がタイムアウトしました") from exc
        except OSError as exc:
            raise SystemdError(f"systemctl --user {command} を起動できません: {exc}") from exc
        if check and result.returncode != 0:
            detail = result.stderr.strip().splitlines()[-1:] or [""]
            raise SystemdError(
                f"systemctl --user {command} に失敗しました "
                f"(終了コード {result.returncode}) {detail[0]}".rstrip()
            )
        return result
