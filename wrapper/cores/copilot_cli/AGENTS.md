# cores/copilot_cli — GitHub Copilot CLI のコア

手元の `copilot` コマンドを `-p` の非対話モード・`--output-format json` で子プロセスとして 1 回起動し、JSONL を読んで結果を正規化する。SDK コア（[`../copilot`](../copilot/AGENTS.md)）と違って extra は要らない。挙動（権限・保護・上限・認証）は [`../../AGENTS.md` の cores/copilot_cli](../../AGENTS.md#corescopilot_cli)、コア共通の約束は [`../AGENTS.md`](../AGENTS.md)。

## ファイル

- `core.py` — 本体（設定の検証、`run()` での `copilot` の解決）
- `test_copilot_cli_core.py` — 単体テスト（本物の `copilot` は起動しない）
- `__init__.py` — `CORE` の再公開

## 変更するとき

- 挙動を変えたら `../../AGENTS.md` の該当節とコア一覧の状態を更新する
- 設定キー（`[cores.copilot_cli]` / `limits.copilot_cli`）を変えたら `../../config.example.toml` のコメントも更新する
- テストで本物の `copilot` を起動しない（`command` を必ず偽の CLI か存在しない名前に向ける。起動すると API を呼んでクレジットを使う）

## テスト

アンブレラのルートで `uv run pytest workflow/wrapper/cores/copilot_cli`（実 API は呼ばない）。
