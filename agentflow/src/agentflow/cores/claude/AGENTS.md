# cores/claude — Claude Agent SDK のコア

Claude Agent SDK を包み、`CORE` を公開する。挙動（権限・保護・上限・認証）は [`../../AGENTS.md` の cores/claude](../../../../AGENTS.md#coresclaude)、コア共通の約束は [`../AGENTS.md`](../AGENTS.md)。

## ファイル

- `core.py` — 本体（設定の検証と `run()`。SDK は `run()` 内で遅延 import）
- `test_claude_core.py` — SDK をスタブした単体テスト
- `__init__.py` — `CORE` の再公開

## 変更するとき

- 挙動を変えたら `../../AGENTS.md` の該当節とコア一覧の状態を更新する
- 設定キー（`limits.claude` / `options.claude` など）を変えたら `../../config.example.toml` のコメントも更新する
- SDK は extra `claude` で入る（アンブレラのルートで `uv sync --package agentflow --extra claude`）

## テスト

アンブレラのルートで `uv run pytest workflow/agentflow/src/agentflow/cores/claude`（実 API は呼ばない）。
