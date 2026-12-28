"""設定と ``.env`` の場所。``issue-to-pr`` も、名前を渡して使う。

- 設定: ``--config`` → 環境変数 → ``$XDG_CONFIG_HOME/<名前>/config.toml``（既定は ``~/.config``）
  → clone の中の ``config.toml``
- ``.env``: ``$XDG_CONFIG_HOME/<名前>/.env`` → clone の中の ``.env``

作業先のフォルダは探さない。他人も書けるリポジトリでありうるので、コミットされた設定や ``.env`` で、
任意のコマンドが動いたり費用の上限が変わったりする。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

CONFIG = "config.toml"
EXAMPLE = "config.example.toml"


class PathError(ValueError):
    pass


def _absolute(path: str | Path) -> Path:
    # シンボリックリンクは辿らない。設定の中の相対パスの基準を、利用者が置いた場所にするため。
    return Path(os.path.abspath(Path(path).expanduser()))


@dataclass(frozen=True)
class Places:
    name: str
    project: Path
    """clone の中のパッケージのフォルダ。エディタブルインストールでも clone を指す。"""
    variable: str
    """設定の場所を指定する環境変数。"""

    @property
    def user_dir(self) -> Path:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or "~/.config").expanduser()
        # 相対パスは XDG の仕様どおり無視する。使うと、作業先の設定を読むことになる。
        if not base.is_absolute():
            base = Path.home() / ".config"
        return base / self.name

    def config_candidates(self) -> list[Path]:
        """指定が無いときに設定を探す場所（優先順）。"""
        return [self.user_dir / CONFIG, self.project / CONFIG]

    def env_candidates(self) -> list[Path]:
        """``.env`` を探す場所（優先順）。"""
        return [self.user_dir / ".env", self.project / ".env"]

    def find_config(self, given: Path | None = None) -> Path:
        """使う設定。指定されたものは、無くてもほかを探さない（読み込みで止まる）。"""
        if chosen := given or os.environ.get(self.variable, "").strip():
            return _absolute(chosen)
        candidates = self.config_candidates()
        for path in candidates:
            if path.is_file():
                return path
        listed = "\n".join(f"  {path}" for path in candidates)
        raise PathError(f"設定がありません。探した場所:\n{listed}\n{self.name} init で作れます")

    def init(self) -> list[str]:
        """見本を写し、利用者に見せる行を返す。既にあれば上書きせずに止まる。"""
        path, clone = self.config_candidates()
        path.parent.mkdir(parents=True, exist_ok=True)
        example = (self.project / EXAMPLE).read_bytes()
        try:
            with path.open("xb") as file:
                file.write(example)
        except FileExistsError:
            raise PathError(f"設定が既にあります。上書きしません: {path}") from None
        lines = [
            f"設定を作りました: {path}",
            f"ANTHROPIC_API_KEY は環境変数か {self.env_candidates()[0]} に書いてください",
        ]
        if clone.is_file():
            lines.append(f"注意: 今後は、次の設定より優先されます: {clone}")
        if (used := self.find_config()) != path:
            lines.append(f"注意: {self.variable} の設定のほうが優先されます: {used}")
        return lines
