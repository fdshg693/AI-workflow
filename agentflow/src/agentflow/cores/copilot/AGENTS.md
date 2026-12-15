# cores/copilot — GitHub Copilot SDK のコア

GitHub Copilot SDK を包み、`CORE` を公開する。挙動（権限・保護・上限・認証）は [`../../AGENTS.md` の cores/copilot](../../../../AGENTS.md#corescopilot)、コア共通の約束は [`../AGENTS.md`](../AGENTS.md)。

## ファイル

- `core.py` — 本体（設定の検証と `run()`。SDK は `run()` 内で遅延 import）
- `test_copilot_core.py` — SDK をスタブした単体テスト
- `__init__.py` — `CORE` の再公開

## 変更するとき

- 挙動を変えたら `../../AGENTS.md` の該当節とコア一覧の状態を更新する
- 設定キー（`limits.copilot` / `options.copilot` など）を変えたら `../../config.example.toml` のコメントも更新する
- SDK は extra `copilot` で入る（アンブレラのルートで `uv sync --package agentflow --extra copilot`）

## テスト

アンブレラのルートで `uv run pytest workflow/agentflow/src/agentflow/cores/copilot`（実 API は呼ばない）。
