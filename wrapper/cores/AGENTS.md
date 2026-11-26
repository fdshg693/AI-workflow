# cores/ — SDK ごとのコア

各フォルダが 1 つの SDK を包み、`common.interface.Core` を満たす `CORE` を公開する。SDK は `run()` の中で遅延 import する（SDK 未導入でも設定の読み込みとテストが通るように）。

| コア                         | SDK                |
| ---------------------------- | ------------------ |
| [claude](claude/AGENTS.md)   | Claude Agent SDK   |
| [codex](codex/AGENTS.md)     | Codex SDK          |
| [cursor](cursor/AGENTS.md)   | Cursor SDK         |
| [copilot](copilot/AGENTS.md) | GitHub Copilot SDK |

各コアの挙動（権限・保護・上限・認証）と確認状況は [`../AGENTS.md` のコア一覧](../AGENTS.md#コア一覧)、コアを足す手順は [同・コアを足す手順](../AGENTS.md#コアを足す手順)。

## フォルダの中身（共通）

- `__init__.py` — `CORE` を再公開する
- `core.py` — 本体。`parse_config` / `parse_provider` / `parse_limits` / `parse_options` と `run()`
- `test_<name>_core.py` — SDK をスタブして実 API を呼ばない単体テスト

## テスト

アンブレラのルートで `uv run pytest workflow/wrapper/cores`（1 つだけなら `workflow/wrapper/cores/<name>`）。
