"""設定・.env・ログの場所の解決。

作業先（cwd の Git トップレベル。Git の外なら cwd）を `project_root` と呼び、その `.agentflow/` に作業先ごとの
設定・.env・ログを置く。解決順は common/AGENTS.md の「設定とログの場所」が正。

- 設定: `--config` → `AGENTFLOW_CONFIG` → `<project_root>/.agentflow/config.toml`
  → `$XDG_CONFIG_HOME/agentflow/config.toml`（既定 `~/.config/...`）→ `<app_dir>/config.toml`。最初に見つかったもの
- .env: `<project_root>/.agentflow/.env` → ユーザー共通 → `<app_dir>/.env` のうち、あるものを全部（先に読んだ値が優先）
- ログ: `--log-dir` → `AGENTFLOW_LOG_DIR` → `<project_root>/.agentflow/logs/`

`app_dir` は、コアを使う側のパッケージが起動時に use_app_dir() で登録する自分のフォルダ。登録が無ければ探さない。

`.agentflow/` は作るときに `.agentflow/.gitignore`（中身 `*`）を書き、作業先の `.gitignore` を触らずに自分を ignore する。
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

# src/agentflow/common/paths.py → parents[3] が workflow/agentflow/（pyproject.toml のある場所）
AGENTFLOW_ROOT = Path(__file__).resolve().parents[3]

STATE_DIR_NAME = ".agentflow"
CONFIG_NAME = "config.toml"
ENV_NAME = ".env"
LOG_DIR_NAME = "logs"
LOG_FILE_NAME = "agent.jsonl"
GITIGNORE_TEXT = "*\n"

CONFIG_ENV = "AGENTFLOW_CONFIG"
LOG_DIR_ENV = "AGENTFLOW_LOG_DIR"

_app_dir: Path | None = None


def use_app_dir(path: Path | None) -> None:
    """設定と .env を最後に探すフォルダを決める（None で外す）。プロセスに 1 つで、使う側が起動時に呼ぶ。

    引数で渡さないのは、コアの実装が出すエラー文（env_hint）にも同じ場所を載せるため。
    """
    global _app_dir
    _app_dir = path


def _app_files(name: str) -> list[Path]:
    return [] if _app_dir is None else [_app_dir / name]


def project_root(cwd: Path | None = None) -> Path:
    """cwd の Git トップレベル。Git の外（または git が無い）なら cwd。"""
    cwd = Path(cwd or Path.cwd()).resolve()
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=cwd,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError:
        return cwd
    top = out.stdout.strip()
    return Path(top).resolve() if out.returncode == 0 and top else cwd


def state_dir(root: Path | None = None) -> Path:
    """`<project_root>/.agentflow`（作らない）。"""
    return (root or project_root()) / STATE_DIR_NAME


def user_config_dir() -> Path:
    """`$XDG_CONFIG_HOME/agentflow`（未設定・空なら `~/.config/agentflow`）。"""
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base).expanduser() / "agentflow"


def ensure_state_dir(root: Path | None = None) -> Path:
    """`.agentflow/` を作り、`.gitignore`（`*`）が無ければ書く。作業先の `.gitignore` は触らない。"""
    directory = state_dir(root)
    directory.mkdir(parents=True, exist_ok=True)
    ignore = directory / ".gitignore"
    if not ignore.exists():
        ignore.write_text(GITIGNORE_TEXT, encoding="utf-8")
    return directory


def prepare_log_dir(log_dir: Path) -> Path:
    """ログディレクトリを作る。`.agentflow/` の下なら、先にその `.agentflow/` を ignore させる。"""
    log_dir = Path(log_dir)
    for parent in (log_dir, *log_dir.parents):
        if parent.name == STATE_DIR_NAME:
            ensure_state_dir(parent.parent)
            break
    log_dir.mkdir(parents=True, exist_ok=True)
    return log_dir


def config_candidates(root: Path | None = None) -> list[Path]:
    """CLI・環境変数の指定が無いときに探す設定の場所（優先順）。"""
    return [
        state_dir(root) / CONFIG_NAME,
        user_config_dir() / CONFIG_NAME,
        *_app_files(CONFIG_NAME),
    ]


def resolve_config_path(cli: Path | None = None, *, root: Path | None = None) -> Path:
    """使う config.toml。CLI・環境変数の指定はそのまま返す（無ければ読み込みで止まる）。

    どこにも無ければ、探した場所を並べた FileNotFoundError にする。
    """
    if cli is not None:
        return Path(cli).expanduser().resolve()
    env = os.environ.get(CONFIG_ENV)
    if env:
        return Path(env).expanduser().resolve()
    candidates = config_candidates(root)
    for path in candidates:
        if path.is_file():
            return path.resolve()
    listed = "、".join(str(p) for p in candidates)
    example = next(iter(_app_files("config.example.toml")), "見本の config.example.toml")
    raise FileNotFoundError(
        f"設定がありません（探した場所: {listed}）。"
        f"{example} をどれかにコピーするか、--config で指定してください"
    )


def env_files(root: Path | None = None) -> list[Path]:
    """読む .env の場所（優先順。無いものも含む）。"""
    return [
        state_dir(root) / ENV_NAME,
        user_config_dir() / ENV_NAME,
        *_app_files(ENV_NAME),
    ]


def env_hint(root: Path | None = None) -> str:
    """API キーが無いときのエラー文に添える、探した .env の一覧。"""
    return "、".join(str(p) for p in env_files(root))


def resolve_log_dir(cli: Path | None = None, *, root: Path | None = None) -> Path:
    """agent.jsonl・runs/・各コアの home を置くディレクトリ（作らない）。"""
    if cli is not None:
        return Path(cli).expanduser().resolve()
    env = os.environ.get(LOG_DIR_ENV)
    if env:
        return Path(env).expanduser().resolve()
    return state_dir(root) / LOG_DIR_NAME


def log_file_in(log_dir: Path) -> Path:
    return Path(log_dir) / LOG_FILE_NAME


def default_log_file() -> Path:
    """log_file を渡されなかったときの agent.jsonl（`resolve_log_dir()` の下）。"""
    return log_file_in(resolve_log_dir())


def core_home(log_dir: Path | None, name: str) -> Path:
    """コアの専用 home（`<log_dir>/<name>`）。log_dir が None なら既定のログディレクトリ。"""
    return Path(log_dir or resolve_log_dir()) / name


def state_protected_paths(workdir: Path, root: Path | None = None) -> tuple[Path, ...]:
    """エージェントに書き換え・読み取りをさせない `.agentflow/` のファイル。

    workdir と project_root のどちらかがもう一方を含むときだけ返す（無関係な場所の実行では何も足さない）。
    ログは実行中にコアやアプリ自身が書くので含めない。
    """
    root = (root or project_root()).resolve()
    workdir = Path(workdir).resolve()
    if not (workdir.is_relative_to(root) or root.is_relative_to(workdir)):
        return ()
    directory = state_dir(root)
    return (directory / CONFIG_NAME, directory / ENV_NAME, directory / ".gitignore")
