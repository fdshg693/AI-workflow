---
type: Plan Step
---

# Step 2: `--show` で表示を選ぶ

## やること

`minimal_agent`・`todo_runner`・`todo_detail_runner` に `--show final|tools` を足す。

| 値              | 画面に出すもの                                                                                                   |
| --------------- | ---------------------------------------------------------------------------------------------------------------- |
| `final`         | エージェントの呼び出しごとに、最後の応答だけ（失敗したときは原因も）。反復の見出し・検証・終了の行は今のまま出す |
| `tools`（既定） | 発話、ツール名と入力の要約、終了の要約                                                                           |

## 読むべきファイル・実行推奨Grep

**引数の渡し方を確かめるため（優先度: 高）**

- 読む: `agentflow-workflows/src/agentflow_workflows/command.py` の `add_model_arg`・`run_todo_loop`
- 読む: `agentflow-workflows/src/agentflow_workflows/minimal_agent/minimal_agent.py`

**出力を固定しているテストを知るため（優先度: 中）**

- 読む: `agentflow-workflows/src/agentflow_workflows/todo_runner/test_output.py`、`conftest.py` の `capture_stdout`
- 読む: `agentflow-workflows/src/agentflow_workflows/test_command.py`・`test_contract.py`

## 触るファイル

### 変更

- `agentflow/src/agentflow/common/run.py` — 最後の応答だけを出す表示関数
- `agentflow-workflows/src/agentflow_workflows/command.py` — `--show` の定義と、値から表示関数を選ぶ処理。`run_todo_loop` から `on_event` に渡す
- `agentflow-workflows/src/agentflow_workflows/minimal_agent/minimal_agent.py` — 同じ引数、設定の行と失敗の知らせの出力先、先頭の使い方
- `agentflow/src/agentflow/common/test_run.py`、`agentflow-workflows` の `test_command.py`・`minimal_agent/test_minimal_agent.py`・`todo_runner/test_output.py`
- `agentflow-workflows/src/agentflow_workflows/` の `AGENTS.md`・`minimal_agent/AGENTS.md`・`todo_runner/AGENTS.md`・`todo_detail_runner/AGENTS.md`
- `_plugin/workflow-tools/skills/agentflow-cli/SKILL.md`

## 決定事項・注意点／落とし穴

| 決定                                                                              | 理由                                                                                                            |
| --------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------- |
| `final` の応答は `agent:` を付けず、そのまま出す                                  | `minimal_agent` の答えを、ほかのコマンドやファイルへそのまま渡せる                                              |
| `minimal_agent` の設定の行と失敗の知らせは、`--show` の値によらず標準エラーに出す | 標準出力を答えだけにするため。失敗の知らせは `run()` の中で出しており、値で切り替えるには引数を増やす必要がある |
| `final` でも、成功以外で終わったときは `result` の要約を標準エラーに出す          | 認証エラーなどの具体的な原因は `result` にしか載らないコアがある。中断の行だけでは分からない                    |
| `run()` の引数は増やさず、今ある `on_event` に渡す                                | 表示の差し替え口はもうある。足りないのは CLI からの指定だけ                                                     |

- `--show` は設定より先に読む必要が無い。`preparse_path_args` には足さない。
- `final` では、長い呼び出しの間、画面に何も出ない。`--help` にそう書く。
- 上限やタイムアウトで止まった回は、最後の応答が途中の発話の連結になるか、無いことがある。
- `test_output.py` の今の台本は `AgentResult.text` が空なので、既定の表示の期待値は変わらない。`final` のテストには `text` を入れた台本を使う。

## 計画との差分

- 手元の設定は `minimal_agent` の `max_turns` が 1 で、実モデルの確認が 2 回とも上限で止まった（失敗時の表示の確認にはなった）。上限を 5 にした一時設定で流し直したので、課金は 4 回分。

## ルール更新ポイント

- `agentflow_workflows/AGENTS.md` の「書き方の約束」: 新しいワークフローも `--show` を登録し、選ばれた表示関数を `on_event` に渡す。
- `minimal_agent/AGENTS.md`: `--show` と、標準出力・標準エラーの分け方。
- `todo_runner/AGENTS.md`・`todo_detail_runner/AGENTS.md`: 主なオプションに `--show`。
- `agentflow-cli` スキル: 結果だけ要るときは `--show final`、途中は後から `runs show --iteration N --events` で見られること。`meta.version` を上げる。

## 作業単位

- [x] `--show` と表示関数、テスト、ワークフローの `AGENTS.md`
- [x] `agentflow-cli` スキル

## 進め方

- **実行主体**: メイン。
- 検証: Step 1 と同じテスト。加えて実際のモデル（claude の一番安いエイリアス）で、ファイルを 1 つ読ませる `minimal_agent` を `--show final` と `--show tools` で 1 回ずつ流す。`final` は標準エラーを捨てて答えだけになること、`tools` は読んだファイルが分かることを見る。課金は 2 回分。
