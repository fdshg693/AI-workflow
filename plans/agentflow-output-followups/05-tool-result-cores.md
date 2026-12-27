---
type: Plan Step
---

# Step 5: 残りのコアでツールの結果を流す

## やること

codex・cursor・copilot・copilot_cli・cline・agy で `tool_result` を流す。

| コア        | 結果の出どころ                                                                                                                                   |
| ----------- | ------------------------------------------------------------------------------------------------------------------------------------------------ |
| codex       | 完了した item: コマンドは `aggregated_output` と `exit_code`、MCP は `result` / `error`、動的ツールは `content_items`、ファイルの変更は `status` |
| cursor      | `tool_call` の `status` が `completed` / `error` のときの `result`                                                                               |
| copilot     | `tool.execution_complete` の `result.content` / `error.message`。ツール名は `tool.execution_start` の ID から引く                                |
| copilot_cli | 同じ名前のイベントの `result.content` / `error.message`（セッションの記録で確認。標準出力も同じかは未確認）                                      |
| cline       | ブリッジの `tool-finished` の `tool-result`                                                                                                      |
| agy         | `tool_info.output`（[Headless mode](https://antigravity.google/docs/cli/headless)）                                                              |

## 読むべきファイル・実行推奨Grep

**今の通知の場所を確かめるため（優先度: 高）**

- Grep: `emit\("tool"`（`agentflow/src/agentflow/cores/`）
- 読む: `agentflow/src/agentflow/cores/cline/bridge/lib/runner.mjs` の `tool-finished`、`cline/core.py` の `_emit`

**SDK の項目を確かめるため（優先度: 高）**

- Grep: `^class (CommandExecution|McpToolCall|DynamicToolCall|FileChange|CollabAgentToolCall)ThreadItem`（codex SDK の `generated/v2_all.py`）、`^class ToolExecutionComplete(Data|Result|Error)`（copilot SDK の `generated/session_events.py`）、`class SDKToolUseMessage`（cursor SDK の `types.py`）。`rg -uu` で引く
- 読む: `agentflow/src/agentflow/cores/copilot_cli/testdata/read_only.jsonl` — `tool.execution_complete` は中身を削って保存してある。実物は `agentflow-workflows/logs/copilot_cli_home/session-state/*/events.jsonl`（この端末だけ）にある

## 触るファイル

### 変更

- `agentflow/src/agentflow/cores/{codex,cursor,copilot,copilot_cli,cline,agy}/core.py` とテスト
- `agentflow/src/agentflow/cores/cline/bridge/lib/runner.mjs`・`bridge/test-runner.mjs`
- `agentflow/src/agentflow/cores/copilot_cli/testdata/` — 結果の項目を足す（短い中身に置き換える）
- `cores/` の `cline`（ブリッジの `event` の項目）・`codex`・`copilot_cli`・`agy` の `AGENTS.md`
- `agentflow-workflows/src/agentflow_workflows/command.py` の `--help` と `agentflow-cli` スキル — 「claude だけ」の断りを外す

## 決定事項・注意点／落とし穴

| 決定                                                                                        | 理由                                                                    |
| ------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------- |
| cline と agy の失敗は、今の `tool` イベント（`ツール名: エラー`）のままにし、結果は流さない | `tools` の表示を変えない。両方を流すと、`results` で同じ失敗が 2 回出る |
| codex のファイルの変更は、状態だけを結果にする                                              | 差分の本文を渡さないという入力の決まりに合わせる                        |
| codex のサブエージェントの呼び出し（`collabAgentToolCall`）は、結果を流さない               | 出力に当たる項目が無い                                                  |

- どのコアも、結果を文字列にしてから渡す（Step 4 の決定）。cline と cursor の結果は構造だけのことがある。
- codex は完了時に入力と結果が同時に届くので、`tool` と `tool_result` を続けて流す。項目の数え方（`max_items`）は変えない。
- cursor は今、`running` のときだけ通知している。`completed` で入力をもう一度流さない。
- agy で保留した入力（Step 2）は、結果より前に出す。
- agy の `read_file` の `output` は、中身ではなく `1 lines, 40 bytes` のような要約（1.6.4 の実機で確認）。そのまま流す。この Mac で実機を試せるので、実装後に `minimal_agent` で 1 回確かめる。
- cline の `tool-result` には `toolName` の無いものがある（既存のテスト）。名前が無くても落とさない。
- copilot_cli は、失敗でも `result` が付くことがある。失敗なら `error` を優先する。
- cline のブリッジのテストはイベントを完全一致で比べている。ログ（`cline_home`）の書き方は変えない。

## ルール更新ポイント

- `cores/cline/AGENTS.md`: ブリッジの `event` の種類。
- `cores/cline/AGENTS.md`・`cores/agy/AGENTS.md`: 失敗は `tool` として出ること。
- `cores/codex/AGENTS.md`: ファイルの変更は状態だけ、サブエージェントの呼び出しは結果を流さないこと。
- `agentflow-cli` スキル: 断りを外し、`meta.version` を上げる。

## 作業単位

- [ ] codex・cursor・copilot
- [ ] copilot_cli（先に標準出力の項目名を確かめる）
- [ ] cline（ブリッジを含む）・agy、`--help` とスキルの断りを外す

## 進め方

- **実行主体**: メイン。
- copilot_cli は、この Mac の `copilot` を、コアと同じフラグ・専用 home で直接 1 回動かし、ファイルを 1 つ読ませて標準出力を取る（課金 1 回）。`minimal_agent` 経由ではコアが行を捨てるので残らない。項目名を確かめてから実装する。
- 検証: 概要の「進め方」の 3 つを同時に流す。agy は 1 回流す。cursor・copilot・codex・cline は実モデルでは流さない（報告事項に記載）。
