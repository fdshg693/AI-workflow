# cores/copilot_cli — GitHub Copilot CLI のコア

手元の `copilot` コマンドを `-p` の非対話モード・`--output-format json` で子プロセスとして 1 回起動し、JSONL を読んで結果を正規化する。SDK コア（[`../copilot`](../copilot/AGENTS.md)）と違って extra は要らない。挙動（権限・保護・上限・認証）は [`../../AGENTS.md` の cores/copilot_cli](../../../../AGENTS.md#corescopilot_cli)、コア共通の約束は [`../AGENTS.md`](../AGENTS.md)。

## ファイル

- `core.py` — 本体。設定の検証、引数・環境変数の組み立て（`build_argv` / `build_env`）、子プロセスの起動と停止、stdout の JSONL の解釈（`_RunState`）、専用 home のセッションの記録からのトークン数の読み取り（`SessionUsage`）、結果の正規化
- `test_copilot_cli_core.py` — 単体テスト。偽の CLI を子プロセスとして起動する（本物の `copilot` は起動しない）
- `testdata/fake_copilot.py` — 偽の `copilot`。`FAKE_COPILOT_SCENARIO` の台本で JSONL を出し、`$COPILOT_HOME/session-state/<id>/events.jsonl` に usage を書き、受け取った引数・環境変数を `FAKE_COPILOT_RECORD` に残す
- `testdata/read_only.jsonl` / `read_only.session.jsonl` — CLI 1.0.119 の実機の出力（stdout と、セッションの記録の `session.usage_record`）。パスを `/work` に置き換え、使わない中身を削ったもの。CLI を上げて形が変わったら取り直す
- `__init__.py` — `CORE` の再公開

## 出力の読み方（CLI 1.0.119 で確認）

- stdout は 1 行 1 イベント。逐次のイベントは `data` の下、最後の `result` はトップレベルに `sessionId` / `exitCode` / `usage`（`premiumRequests` など）
- ターンは `assistant.turn_start`、発話・モデル・出力トークンは `assistant.message`、ツールは `tool.execution_start` の `toolName`、CLI の版は `session.start` の `copilotVersion`
- 入力トークンは stdout に出ない。`session.usage_record`（`inputTokens` / `outputTokens` / `cacheReadTokens` / `cacheWriteTokens` / `reasoningTokens`）が専用 home のセッションの記録にだけ書かれるので、`assistant.message` を受けるたびに追いかけて読む
- 知らないイベント・JSON でない行は無視する（JSON でない行は `extra.non_json_lines` に数だけ残す）

## ツール名（CLI 1.0.125 で確認）

- 実際にモデルに出たツールはセッションの記録の `session.tool_baseline` で分かる
- Claude 系（`anthropic:capi:...`）: `view` / `glob` / `grep` / `create` / `edit`。GPT 系（`responses:capi:...`）: `view` / `glob` / `rg` / `apply_patch`
- `--available-tools` に並べた名前のうち、そのモデルに無いもの・存在しないものはエラーにならず黙って落ちる
- `create` の引数は `path` / `file_text` だけで、親フォルダを作れない。`apply_patch` の `*** Add File:` は親フォルダを作る。`write(<path>)` の拒否は `apply_patch` にも効く（パッチは部分適用される）
- `read(<path>)` の拒否は `grep` / `rg` の引数のパスにしか照合されず、結果に含まれるファイルは外されない。だから検索ツールは見せない

## 変更するとき

- 挙動を変えたら `../../AGENTS.md` の該当節とコア一覧の状態を更新する
- 設定キー（`[cores.copilot_cli]` / `limits.copilot_cli`）を変えたら `../../config.example.toml` のコメントも更新する
- テストで本物の `copilot` を起動しない（`command` を必ず偽の CLI か存在しない名前に向ける。起動すると API を呼んでクレジットを使う）

## テスト

アンブレラのルートで `uv run pytest workflow/agentflow/src/agentflow/cores/copilot_cli`（実 API は呼ばない）。
