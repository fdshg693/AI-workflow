---
type: Plan Step
---

# Step 1: ツールの入力と最後の応答をイベントと記録に載せる

## やること

ツールのイベントに入力の要約を付け、最後の応答を `final` イベントとして流す。画面・`events.jsonl`・`runs show` のすべてで見えるようにする。

## 読むべきファイル・実行推奨Grep

**イベントの流れを確かめるため（優先度: 高）**

- 読む: `agentflow/src/agentflow/common/run.py` の `print_event`・`run_agent` の `handle_event`
- 読む: `agentflow/src/agentflow/common/run_record.py` の `wrap_on_event`・`read_events`
- Grep: `emit\("tool"|_summarize`（`agentflow/src/agentflow/cores/`）

**SDK ごとの入力の項目を確かめるため（優先度: 高）**

- 読む: `agentflow/src/agentflow/cores/copilot_cli/testdata/read_only.jsonl` の `tool.execution_start` — 入力は `arguments`
- Grep: `class ToolExecutionStartData`（copilot SDK の `generated/session_events.py`。`arguments`）、`class SDKToolUseMessage`（cursor SDK の `types.py`。`args`）、`"mcpToolCall"|"dynamicToolCall"|"collabAgentToolCall"`（codex SDK の `generated/v2_all.py`。前の 2 つは `arguments`）。`.venv` は ignore されるので `rg -uu` で引く

**壊れるテストを知るため（優先度: 中）**

- Grep: `events.jsonl|AgentEvent\(|observed|emitted`（`agentflow/`・`agentflow-workflows/` の `test_*.py`）

## 触るファイル

### 変更

- `agentflow/src/agentflow/common/interface.py` — `EventKind` に `final`、`AgentEvent` と `Core` の docstring に種類・入力の渡し方・`status`
- `agentflow/src/agentflow/common/run.py` — 入力の要約、`final` の発行、`print_event` の表示
- `agentflow/src/agentflow/common/run_record.py` — `events.jsonl` に `input`（モジュールの docstring も）
- `agentflow/src/agentflow/cores/{claude,codex,cursor,copilot,copilot_cli,cline}/core.py` — 入力を渡す。claude と codex の `_summarize` は消す。cline・copilot_cli・cursor は `result` に `status`
- `agentflow/src/agentflow/cores/cline/bridge/lib/runner.mjs` — `tool` イベントに入力を足す
- `agentflow-workflows/src/agentflow_workflows/runs.py` — `--events` に入力、`--iteration` に最後の応答
- 上のそれぞれのテスト（`common/test_run.py`・`common/test_run_record.py`・各コアの `test_*_core.py`・`bridge/test-runner.mjs`・`test_runs.py`）
- `cores/AGENTS.md`・`cores/cline/AGENTS.md`・`common/docs/run-records.md`・`agentflow-workflows/docs/runs.md`

## 決定事項・注意点／落とし穴

| 決定                                                                                             | 理由                                                                                                              |
| ------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------- |
| コアは入力をそのまま渡し、共通層が 1 行の短い要約にしてから先へ流す                              | 今は claude と codex に同じ処理が重複している。書き込むファイルの中身が、記録や画面に丸ごと出ることも防ぐ         |
| 要約は、項目ごとの長い値を先に縮め、そのあと全体を 200 文字までに切る                            | 先頭から切るだけだと、本文がパスより前にある入力で、対象のファイルが消える                                        |
| codex の `fileChange` は今と同じくパスの一覧だけを渡す。`collabAgentToolCall` は `prompt` を渡す | `changes` をそのまま渡すと差分の本文が混ざる。`collabAgentToolCall` には `arguments` が無い                       |
| `result` イベントには、全コアが `status` を付ける（今は cline・copilot_cli・cursor に無い）      | Step 2 の `final` の表示が、失敗したときだけ原因を出すのに使う                                                    |
| 入力の無いツールのイベントは、今と同じ形で表示・記録する                                         | ツールの失敗（agy・cline は `ツール名: エラー`）と古い記録を、そのまま読めるようにする                            |
| `final` は `run_agent` が、コアの結果の `text` が空でないときに 1 回だけ流す                     | コアに実装を求めないので、漏れが起きない。上限で止まった回も、途中までの応答が残る                                |
| `print_event` は `final` を表示しない                                                            | 同じ文が `text` として表示済み                                                                                    |
| copilot の発話が断片ごとの行に分かれるのは、今回は直さない                                       | 完成まで待って流すと、タイムアウトなどで止まった回の途中の本文が、画面からも記録からも消える                      |
| agy の入力は足さない                                                                             | 手元に `agy` が無く、イベントに入力が載るかを確かめられない。推測で項目名を書かない。ツール名だけの表示は今と同じ |

- `print_event` は知らない種類で `KeyError` になる。`final` を流す変更と同じコミットで直す。
- 切り詰めた入力にも、コマンドに書かれた秘密情報は残りうる。セッションの全文には元から残っており、ログは gitignore 済みなので、伏せ字の処理は作らない。`run-records.md` に 1 行書く。
- `final` は `events.jsonl` で最後の `text` と重複する。見分けられることを優先する。
- 上限や異常で SDK の最終結果が無い回は、`final` が途中の発話の連結になるコアがある（claude・codex・cursor・agy）。`AgentResult.text` の今の決まりなので変えない。
- テストで気をつけるもの: `common/test_run_record.py` には `data` の無い偽のイベントがある。`bridge/test-runner.mjs` は完全一致なので、入力が無いときは項目ごと付けない。
- `runs show --iteration` は、`final` の無い古い記録では最後の応答の行を出さない。

## 計画との差分

- `result` の `status` は cursor にも無かったので、一緒に付けた。
- 要約は、全体が 200 文字に収まらないときだけ、項目ごとの上限を 160・80・40 文字と狭める。値は中ほどを省き、パスの末尾（ファイル名）を残す。

## ルール更新ポイント

- `interface.py` の docstring と `cores/AGENTS.md` の「契約」: ツールの入力は加工せず `input` で渡す。`final` はコアが流さない。`result` には `status` を付ける。
- `run-records.md`: `events.jsonl` の `input` と `final`。`runs.md`: `--events` と `--iteration` の表示。

## 作業単位

- [x] 入力の要約を共通層へ移し、画面・`events.jsonl`・`runs show --events` に出す（claude・codex）
- [x] cursor・copilot・copilot_cli・cline と codex の MCP などのツールで入力を渡す
- [x] `result` の `status`、`final` イベント、`runs show --iteration` の最後の応答

## 進め方

- **実行主体**: メイン。
- 検証（アンブレラのルートで）: `uv run pytest workflow/agentflow`、`pnpm --filter agentflow-cline-bridge test`、`uv run --directory workflow/agentflow-workflows pytest --ignore src/agentflow_workflows/auto_refactor`。最後に `auto_refactor` も含めて 1 回流す（イベントの記録を使うため）。
