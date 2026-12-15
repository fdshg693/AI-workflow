# cores/agy — Antigravity CLI（`agy`）のコア

Antigravity CLI バイナリ（`agy`）を子プロセス実行で包み、`CORE` を公開する。挙動（権限・保護・上限・認証・起動方式）は [`agentflow/AGENTS.md` の cores/agy](../../../../AGENTS.md#coresagy)、コア共通の約束は [`../AGENTS.md`](../AGENTS.md)。

## ファイル

- `core.py` — 本体（設定の検証と `run()`。`--input-format stream-json --output-format stream-json`＋一時 `--settings` JSON で起動し、NDJSON イベントの解析・上限監視・キャンセル時の遮蔽クリーンアップを行う）
- `test_agy_core.py` — Python の偽プロセスを起動して検証する単体テスト（実 `agy` CLI は呼ばない）
- `__init__.py` — `CORE` の再公開

## 変更するとき

- 挙動を変えたら `agentflow/AGENTS.md` の該当節とコア一覧の状態を更新する
- 設定キー（`[cores.agy]` / `limits.agy` / `options.agy`）を変えたら `agentflow/config.example.toml` のコメントも更新する
- `agy` バイナリの存在検査は `run()` の冒頭（`request.limits` 参照前）で行う（未導入でも import・設定読み込み・契約テストが通るように）

## テスト

アンブレラのルートで `uv run pytest workflow/agentflow/src/agentflow/cores/agy`（実 CLI は呼ばない）。
