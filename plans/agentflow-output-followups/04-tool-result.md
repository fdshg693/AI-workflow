---
type: Plan Step
---

# Step 4: ツールの結果を記録し、`--show results` で見せる

## やること

種類 `tool_result` のイベントを足し、共通層・記録・表示を通す。最初のコアとして claude で流す。

| 値              | 画面に出すもの                                             |
| --------------- | ---------------------------------------------------------- |
| `final`         | 今と同じ                                                   |
| `tools`（既定） | 今と同じ。結果は出さない                                   |
| `results`       | `tools` の表示に、ツールごとの結果（失敗かどうかも）を足す |

## 読むべきファイル・実行推奨Grep

**イベントの流れを確かめるため（優先度: 高）**

- 読む: `agentflow/src/agentflow/common/run.py` の `summarize_input`・`print_event`・`print_final`・`handle_event`
- 読む: `agentflow/src/agentflow/common/run_record.py` の `wrap_on_event`
- 読む: `agentflow-workflows/src/agentflow_workflows/runs.py` の `_print_events`、`command.py` の `SHOW_PRINTERS`・`add_show_arg`

**claude の結果の形を確かめるため（優先度: 高）**

- Grep: `class ToolResultBlock|class UserMessage`（claude-agent-sdk の `types.py`。`.venv` は ignore されるので `rg -uu`）
- 読む: `agentflow/src/agentflow/cores/claude/core.py` の `sdk.query` のループと、テストの SDK スタブ

## 触るファイル

### 変更

- `agentflow/src/agentflow/common/interface.py` — `EventKind`、`AgentEvent` と `Core` の docstring
- `agentflow/src/agentflow/common/run.py` — 結果の要約、結果も出す表示関数、`print_event` が結果を無視すること
- `agentflow/src/agentflow/common/run_record.py` — `events.jsonl` の項目（モジュールの docstring も）
- `agentflow/src/agentflow/cores/claude/core.py`
- `agentflow-workflows/src/agentflow_workflows/command.py` — `SHOW_PRINTERS` と `--help`
- `agentflow-workflows/src/agentflow_workflows/runs.py` — `--events` に結果を出す
- `agentflow-workflows/src/agentflow_workflows/minimal_agent/minimal_agent.py` — 先頭の使い方
- 上のそれぞれのテスト、`agentflow-workflows` の `minimal_agent/test_minimal_agent.py`・`todo_runner/test_output.py`
- `cores/AGENTS.md`・`common/docs/run-records.md`・`agentflow-workflows/docs/runs.md`・3 つのワークフローの `AGENTS.md`・`agentflow-cli` スキル

## 決定事項・注意点／落とし穴

| 決定                                                                                                                | 理由                                                                                           |
| ------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------- |
| `text` にツール名、`data` に結果と失敗かどうかを入れる                                                              | `tool` と同じ形にそろえる。並行して呼ばれたときに、どのツールの結果かが分かる                  |
| コアは結果を 1 つの文字列にして渡す。文字の部分をつなぎ、画像などは種類名に置き換え、構造しか無い結果は JSON にする | どこに本文があるかは SDK ごとに違い、コアしか知らない。base64 の本文が記録に混ざるのも防ぐ     |
| 共通層は、その文字列を 500 文字までの 1 行に縮めるだけにする（中ほどを省く）                                        | 結果は入力（200 文字）より長めに要る。エラーは末尾に出ることが多いので、末尾も残す             |
| 結果が空でも、イベントは流す                                                                                        | 何も出さずに成功したことと、結果が届いていないことを見分けられる                               |
| どの `--show` でも `events.jsonl` に記録する                                                                        | 概要の決定のとおり                                                                             |
| 伏せ字の処理は作らない                                                                                              | 秘密情報の形を網羅できず、消えたと思わせるほうが危ない。残りうることを `run-records.md` に書く |

- `print_event` は知らない種類で `KeyError` になる。`tool_result` を流す変更と同じコミットで直す。
- claude の結果のブロックには、ツール名が無く ID だけがある。呼び出しのときに ID と名前の対応を覚える。対応が無い ID でも落とさない。
- claude の結果は `UserMessage` で届き、`content` は文字列のこともある。文字列はツールの結果ではないので流さない。
- 縮めるのは文字列用の処理（`_clip`）だけを使う。`summarize_input` は項目ごとに 160 文字へ縮め、末尾も切り捨てるので、結果には使わない。
- この時点で結果が出るのは claude だけ。`--help` とスキルにそう書き、Step 5 で外す。結果が無いのか、未対応なのかを見分けられるようにするため。
- 古い記録には `tool_result` が無い。`runs show` は今と同じに読めること。

## ルール更新ポイント

- `interface.py` の docstring と `cores/AGENTS.md` の「契約」: `tool_result` の渡し方（文字列にするのはコア、縮めるのは共通層）、文字でない結果の扱い。
- `run-records.md`: `tool_result` の行の項目、長さの上限、読んだファイルの一部が残ること。`runs.md`: `--events` の表示。
- `minimal_agent/AGENTS.md`・`todo_runner/AGENTS.md`・`todo_detail_runner/AGENTS.md`: `--show` の値。
- `agentflow-cli` スキル: `--show results` を使う場面。`meta.version` を上げる。

## 作業単位

- [x] `tool_result` のイベント・要約・記録・`runs show`・`print_event` の対応と、claude のコア
- [ ] `--show results` とテスト、ワークフローの `AGENTS.md`、`agentflow-cli` スキル

## 進め方

- **実行主体**: メイン。
- 検証: 概要の「進め方」の Python の 2 つと、最後に `auto_refactor` のテストを 1 回。3 つは同時に流してよい（時間切れで落ちたら、それだけを流し直す）。加えて `minimal_agent` を haiku で、ファイルを 1 つ読ませて `--show results` と `--show tools` で 1 回ずつ流す（課金 2 回）。前者は結果の行が 1 行に収まること、後者は今の表示と変わらないことを見る。
