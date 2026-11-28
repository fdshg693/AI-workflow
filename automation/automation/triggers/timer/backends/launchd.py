"""ユーザーの GUI ドメインで時刻トリガーの LaunchAgent を管理する。"""

from __future__ import annotations

import hashlib
import os
import plistlib
import re
import stat
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from xml.parsers.expat import ExpatError

from ..config import TimerJob
from . import Change, Registered

LABEL_PREFIX = "com.fdshg693.automation.timer."
LAUNCH_AGENT_OPTION = "--launch-agent"
_RUN_ARGS = ("-I", "-m", "automation.cli", "timer", "run", LAUNCH_AGENT_OPTION, "--")
_LOCK_NAME = ".automation.timer.lock"
_WEEKDAYS = {day: i for i, day in enumerate(("SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"))}
_MAX_INTERVAL_SECONDS = 2**32 - 1  # launchd の StartInterval は uint32_t。
_LAUNCHCTL_TIMEOUT = 10.0
_STOP_TIMEOUT = 15.0
_POLL_INTERVAL = 0.1


class LaunchAgentError(RuntimeError):
    """登録状態が不明、または LaunchAgent を変更できなかった。"""


def agent_label(name: str) -> str:
    return LABEL_PREFIX + hashlib.sha256(name.encode("utf-8")).hexdigest()


def build_plist(job: TimerJob, config: Path, log_dir: Path) -> bytes:
    """launchd に渡す XML を作り、引数と時刻指定を検証する。"""
    try:
        label = agent_label(job.name)
        plist = {
            "Label": label,
            "ProgramArguments": [
                str(Path(sys.executable).absolute()),
                *_RUN_ARGS,
                str(config.resolve()),
                job.name,
            ],
            "EnvironmentVariables": {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin"},
            "StandardOutPath": str(log_dir / f"{label}.stdout.log"),
            "StandardErrorPath": str(log_dir / f"{label}.stderr.log"),
        }
        schedule = job.schedule
        if schedule.type == "interval":
            seconds = schedule.minutes * 60
            if not 0 < seconds <= _MAX_INTERVAL_SECONDS:
                raise ValueError(
                    f"StartInterval は 1〜{_MAX_INTERVAL_SECONDS} 秒の範囲で指定してください"
                )
            plist["StartInterval"] = seconds
        else:
            hour, minute = map(int, schedule.time.split(":"))
            calendar = {"Hour": hour, "Minute": minute}
            if schedule.type == "daily":
                plist["StartCalendarInterval"] = calendar
            else:
                weekdays = sorted({_WEEKDAYS[day.upper()] for day in schedule.days})
                plist["StartCalendarInterval"] = [
                    {**calendar, "Weekday": weekday} for weekday in weekdays
                ]
        contents = plistlib.dumps(plist)
        # XML の改行正規化などで引数が変わる場合も書き込み前に拒否する。
        if plistlib.loads(contents) != plist:
            raise ValueError("plist で元の値を保持できません")
    except (ValueError, OSError, RuntimeError, ExpatError) as exc:
        raise LaunchAgentError(f"{job.name!r}: plist を生成できません: {exc}") from exc
    return contents


class _UniqueKeys(dict):
    def __setitem__(self, key, value):
        if key in self:
            raise ValueError("plist のキーが重複しています")
        super().__setitem__(key, value)


def _read_plist(path: Path) -> tuple[str, bytes]:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError("通常ファイルが必要です")
            contents = stream.read()
        plist = plistlib.loads(contents, dict_type=_UniqueKeys)
        argv = plist.get("ProgramArguments") if isinstance(plist, dict) else None
        if (
            not isinstance(argv, list)
            or len(argv) != len(_RUN_ARGS) + 3
            or not all(isinstance(arg, str) and "\x00" not in arg for arg in argv)
            or tuple(argv[1:-2]) != _RUN_ARGS
            or not Path(argv[0]).is_absolute()
            or not Path(argv[-2]).is_absolute()
        ):
            raise ValueError("ProgramArguments が管理形式と一致しません")
        name = argv[-1]
        label = agent_label(name)
        if (
            not name.strip()
            or "/" in name
            or "\\" in name
            or plist.get("Label") != label
            or path.name != f"{label}.plist"
            or "Program" in plist
        ):
            raise ValueError("ラベル・ファイル名・起動引数が管理形式と一致しません")
    except (
        OSError,
        ValueError,
        plistlib.InvalidFileException,
        ExpatError,
        OverflowError,
        TypeError,
        RecursionError,
    ) as exc:
        raise LaunchAgentError(f"{path.name}: 管理 plist を確認できません: {exc}") from exc
    return name, contents


class LaunchAgents:
    """1 件の失敗で止め、途中まで適用した状態（未ロードの plist など）は次の同期で修復する。"""

    continue_on_error = False

    def __init__(self, home: Path | None = None) -> None:
        home = Path.home() if home is None else home
        self.directory = (home / "Library" / "LaunchAgents").resolve()
        self.log_dir = (home / "Library" / "Logs" / "automation").resolve()
        self.domain = f"gui/{os.getuid()}"
        if "\n" in str(self.directory) or "\r" in str(self.directory):
            raise LaunchAgentError("LaunchAgents のパスに改行があるため、登録元を判定できません")

    def definition(self, job: TimerJob, config: Path) -> bytes:
        return build_plist(job, config, self.log_dir)

    def registrations(self) -> dict[str, Registered]:
        """検証できた plist と、対応するサービスのロード状態を返す。"""
        return self._discover()

    def check_new(self, name: str) -> None:
        """plist のない同名サービスがロード済みなら拒否する。"""
        self._is_loaded(name, None)

    def apply(self, change: Change, definition: object | None, current: Registered | None) -> None:
        action, name = change.action, change.name
        path = self._path(name)
        loaded = current is not None and current.status == "loaded"
        try:
            if definition is not None:
                self.log_dir.mkdir(parents=True, exist_ok=True)
            if loaded:
                self._unload(name, path)
            if definition is None:
                path.unlink()
                return
            if current is None or current.definition != definition:
                self._write_plist(path, definition, replace=current is not None)
            self._launchctl("bootstrap", self.domain, str(path))
        except (OSError, LaunchAgentError) as exc:
            raise LaunchAgentError(f"{name!r} の {action} に失敗しました: {exc}") from exc

    def _path(self, name: str) -> Path:
        return self.directory / f"{agent_label(name)}.plist"

    @contextmanager
    def lock(self) -> Iterator[None]:
        import fcntl

        self.directory.mkdir(parents=True, exist_ok=True)
        fd = os.open(
            self.directory / _LOCK_NAME,
            os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK,
            0o600,
        )
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise LaunchAgentError("同期ロックには通常ファイルが必要です")
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def _discover(self) -> dict[str, Registered]:
        self._check_domain()
        try:
            paths = sorted(self.directory.iterdir())
        except FileNotFoundError:
            paths = []
        installed = {}
        for path in paths:
            if path.name.casefold().startswith(LABEL_PREFIX) and path.suffix.casefold() == ".plist":
                name, contents = _read_plist(path)
                status = "loaded" if self._is_loaded(name, path) else "unloaded"
                installed[name] = Registered(status, contents)
        return installed

    @staticmethod
    def _write_plist(path: Path, contents: bytes, *, replace: bool) -> None:
        stream = NamedTemporaryFile(dir=path.parent, delete=False)
        temporary = Path(stream.name)
        try:
            with stream:
                stream.write(contents)
            if replace:
                temporary.replace(path)
            else:
                os.link(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def _check_domain(self, *, timeout: float = _LAUNCHCTL_TIMEOUT) -> None:
        self._launchctl("print", self.domain, timeout=timeout)

    def _is_loaded(
        self, name: str, path: Path | None, *, timeout: float = _LAUNCHCTL_TIMEOUT
    ) -> bool:
        target = f"{self.domain}/{agent_label(name)}"
        result = self._launchctl("print", target, allowed=(113,), timeout=timeout)
        if result.returncode == 113:
            return False
        if path is None:
            raise LaunchAgentError(f"{name!r}: 検証済み plist のない同名サービスが存在します")
        lines = result.stdout.rstrip("\n").split("\n")
        body = lines[1:-1]
        paths = [line for line in body if re.match(r"\t *path\s*=", line)]
        if (
            lines[0] != f"{target} = {{"
            or lines[-1] != "}"
            or any(line and not line.startswith("\t") for line in body)
            or paths != [f"\tpath = {path}"]
        ):
            raise LaunchAgentError(f"{name!r}: サービスの登録元を確認できません ({path})")
        return True

    def _unload(self, name: str, path: Path) -> None:
        target = f"{self.domain}/{agent_label(name)}"
        result = self._launchctl("bootout", target, allowed=(3,))
        deadline = time.monotonic() + _STOP_TIMEOUT

        def remaining() -> float:
            seconds = deadline - time.monotonic()
            if seconds <= 0:
                raise LaunchAgentError("bootout 後の停止確認が期限を超えました")
            return min(seconds, _LAUNCHCTL_TIMEOUT)

        while self._is_loaded(name, path, timeout=remaining()):
            if result.returncode == 3:
                raise LaunchAgentError(
                    "launchctl bootout は終了コード 3 を返しましたが、サービスが残っています"
                )
            time.sleep(min(_POLL_INTERVAL, remaining()))
        self._check_domain(timeout=remaining())

    @staticmethod
    def _launchctl(
        operation: str,
        *args: str,
        allowed: tuple[int, ...] = (),
        timeout: float = _LAUNCHCTL_TIMEOUT,
    ) -> subprocess.CompletedProcess[str]:
        try:
            result = subprocess.run(
                ["/bin/launchctl", operation, *args],
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise LaunchAgentError(
                f"launchctl {operation} {args[0]} がタイムアウトしました"
            ) from exc
        except OSError as exc:
            raise LaunchAgentError(f"launchctl {operation} {args[0]} を起動できません") from exc
        if result.returncode not in (0, *allowed):
            # print 出力には GUI セッションの環境変数が含まれる。
            raise LaunchAgentError(
                f"launchctl {operation} {' '.join(args)} に失敗しました (終了コード {result.returncode})"
            )
        return result
