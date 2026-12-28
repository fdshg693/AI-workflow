# cores/cursor — Cursor SDK のコア

Cursor SDK を包み、`CORE` を公開する。コア共通の約束・確認の状態・実 API での確かめ方は [`cores/`](../AGENTS.md)。

## ファイル

- `core.py` — 本体（設定の検証と `run()`。SDK は `run()` 内で遅延 import）
- `test_cursor_core.py` — SDK をスタブした単体テスト
- `__init__.py` — `CORE` の再公開

## 挙動

- `CURSOR_API_KEY` で認証する。モデルの variant はコンポーネントの `options.cursor.variant` で渡す。
- 読み取り専用では read / grep / glob / ls を許可する。書き込み可の場合は edit を加える。shell と task は除外する。
- SDK には edit のパスを制限する引数がない。作業ディレクトリを cwd に渡し、作業範囲はプロンプトで指示する。保護ファイルは共通層が事後検査し、変更があれば元に戻す（`protection = post-check`）。
- usage 通知数がターン上限を超えた時点、または累計トークンが上限に達した時点で実行をキャンセルする。usage 通知はターン後に届くため、ターン上限を 1 つ超えることがある。
- 終了後に SDK から請求額を取得できた場合は、セントから換算した USD をログに記録する。

## 変更するとき

- 挙動を変えたら「挙動」の節と[コア一覧](../AGENTS.md)の状態を更新する
- 設定キー（`limits.cursor` / `options.cursor` など）を変えたら `agentflow-workflows/config.example.toml` のコメントも更新する
- SDK は extra `cursor` で入る（アンブレラのルートで `uv sync --package <使う側のパッケージ> --extra cursor`）

## テスト

アンブレラのルートで `uv run pytest workflow/agentflow/src/agentflow/cores/cursor`（実 API は呼ばない）。
