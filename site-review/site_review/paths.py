"""設定と記録の場所。どのフォルダで起動しても見つかるようにする。

- 設定: ``--config`` → ``SITE_REVIEW_CONFIG`` → ``<作業先の Git ルート>/.site-review/config.toml``
  → ``$XDG_CONFIG_HOME/site-review/config.toml``（既定は ``~/.config``）→ clone の中の ``config.toml``
- 記録: ``--data`` → ``SITE_REVIEW_DATA`` → clone の中の ``data/``（サイトの記録があるときだけ）
  → 端末共通の場所

clone の中に記録がある間は、そこを使い続ける。黙って切り替えると ``site.toml`` の ``hide`` が外れ、
隠していた画面が Claude に送られる。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
EXAMPLE = "config.example.toml"
CONFIG_ENV = "SITE_REVIEW_CONFIG"
DATA_ENV = "SITE_REVIEW_DATA"


class PathError(RuntimeError):
    pass


def project_root() -> Path:
    """作業先の Git ルート。Git の外（または git が無い）なら、今のフォルダ。"""
    cwd = Path.cwd()
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError:
        return cwd
    top = out.stdout.strip()
    return Path(top).resolve() if out.returncode == 0 and top else cwd


def project_config() -> Path:
    return project_root() / ".site-review" / "config.toml"


def user_config() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base).expanduser() / "site-review" / "config.toml"


def config_candidates() -> list[Path]:
    """指定が無いときに設定を探す場所（優先順）。"""
    return [project_config(), user_config(), PROJECT / "config.toml"]


def find_config(given: Path | None = None) -> Path:
    """使う設定。指定されたものは、無くてもほかを探さない（読み込みで止まる）。"""
    if chosen := given or os.environ.get(CONFIG_ENV):
        return Path(chosen).expanduser().resolve()
    candidates = config_candidates()
    for path in candidates:
        if path.is_file():
            return path
    listed = "\n".join(f"  {path}" for path in candidates)
    raise PathError(f"設定がありません。探した場所:\n{listed}\nsite-review init で作れます")


def shared_data() -> Path:
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
        return Path(local) / "site-review"
    return Path.home() / ".local" / "share" / "site-review"


def find_data(given: Path | None = None) -> Path:
    """記録を置くフォルダ（作らない）。"""
    if chosen := given or os.environ.get(DATA_ENV):
        return Path(chosen).expanduser().resolve()
    inside = PROJECT / "data"
    # 初めての巡回の前に hide だけを書いたサイトも、記録があるものとして扱う
    if any(any(inside.glob(f"*/{name}")) for name in ("site.json", "site.toml")):
        return inside
    return shared_data()


def init_config(project: bool = False) -> tuple[Path, list[str]]:
    """見本を写す。返すのは、作った設定と、ほかの設定との優先順位の知らせ。"""
    path = project_config() if project else user_config()
    exists = PathError(f"設定が既にあります。上書きしません: {path}")
    if path.exists():
        raise exists
    path.parent.mkdir(parents=True, exist_ok=True)
    if project and not (ignore := path.parent / ".gitignore").exists():
        ignore.write_text("*\n", encoding="utf-8")
    try:
        with path.open("xb") as file:
            file.write((PROJECT / EXAMPLE).read_bytes())
    except FileExistsError:
        raise exists from None
    candidates = config_candidates()
    lower = candidates[candidates.index(path) + 1 :]
    notes = [f"今後は、次の設定より優先されます: {p}" for p in lower if p.is_file()]
    if (used := find_config()) != path.resolve():
        notes.append(f"このフォルダでは、次の設定のほうが優先されます: {used}")
    return path, notes
