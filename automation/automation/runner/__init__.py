"""トリガーにもアクションにも依存しない、コマンドの解決・実行・出力の扱い。"""

from .command import CommandArgument, CommandSpec, ResolvedCommand, TriggerArgument, resolve_argv
from .output import relay, save_log
from .process import RunResult, run_command

__all__ = [
    "CommandArgument",
    "CommandSpec",
    "ResolvedCommand",
    "RunResult",
    "TriggerArgument",
    "relay",
    "resolve_argv",
    "run_command",
    "save_log",
]
