---
type: Plan
status: implementing-in-progress
steps: # 上から実行順
  01-events: done
  02-show-option: done
  99-wrap-up: paused # 削除の了承待ち
---

# agentflow の出力の細かさを選べるようにする 実装プラン

## 要件

- 起動時の引数で、最後の応答だけを見るか、途中の発話とツール呼び出しの概要まで見るかを選べる。
- ツール呼び出しの概要は、ツール名だけでなく、何に対して呼んだか（ファイル・コマンドなど）が分かる。
- どちらで表示しても記録は同じ細かさで残り、後から `agentflow-workflows runs show` で見られる。
- 対象は `minimal_agent`・`todo_runner`・`todo_detail_runner`。
- 対象外: ツールの結果の取得（ユーザーが優先度は高くないとした）、`auto_refactor` の表示（自前の表示を持つ。記録の改善は自動で届く）、`minimal_agent` の途中経過の記録（実行記録を持たない）。

## 現状の問題

- 表示を変える引数が無い。`run()` は `on_event` を受け取るが、`main()` から渡していないので、CLI からは常に「発話の全文 + ツール名 + 終了の要約」になる。
- claude と codex のコアはツールの入力の要約を `AgentEvent.data` に入れているのに、`print_event` も `events.jsonl` も捨てている。ほかのコアは入れてもいない。
- 最後の応答（`AgentResult.text`）は、表示にも `result.json` にも `events.jsonl` にも「最後の応答」として出ない。途中の発話に混ざり、見分けられない。

## 実装ステップ

1. [01-events.md](01-events.md) — ツールの入力の要約と最後の応答を、イベントと記録に載せる
2. [02-show-option.md](02-show-option.md) — `--show` で表示を選ぶ
3. [99-wrap-up.md](99-wrap-up.md) — 報告事項と完了記録

## 主要な決定事項

| 決定                                                                       | 理由                                                                                                         |
| -------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------ |
| 引数は `--show final` と `--show tools` の 2 値。既定は `tools`            | 頼まれた 2 つの見方に対応する。`tools` は今の表示に入力の要約を足したもので、今の使い方を壊さない            |
| 表示だけを切り替え、記録は常に全部残す                                     | `final` で走らせた後に途中を調べたくなっても、課金して走らせ直さずに済む                                     |
| 最後の応答は、共通層が新しい種類のイベント `final` として流す              | どのコアでも同じに扱え、記録にも同じ経路で残る。`text` の最後の 1 件は、コアによっては最後の応答と一致しない |
| `config.toml` のキーと環境変数は作らない                                   | 見方は起動ごとに変わる。要るときに足せる                                                                     |
| ツールの結果は、後で種類 `tool_result` と `--show` の 3 つ目の値として足す | 今回の形を変えずに足せる。結果は長く秘密情報も入りやすいので、切り詰め方と記録するかを別に決める必要がある   |

## 変更/新規ファイル一覧

### 新規

なし

### 変更

- `agentflow/src/agentflow/common/` の `interface.py`・`run.py`・`run_record.py`とテスト
- `agentflow/src/agentflow/cores/` の claude・codex・cursor・copilot・copilot_cli・cline の `core.py` とテスト、`cline/bridge/lib/runner.mjs` とテスト
- `agentflow-workflows/src/agentflow_workflows/` の `runs.py`・`command.py`・`minimal_agent/minimal_agent.py` とテスト
- ドキュメントとスキル（下）

## ルール更新ポイント

- `agentflow/src/agentflow/common/interface.py` の docstring と `cores/AGENTS.md` の「契約」（Step 1）: ツールの入力の渡し方、`result` に付ける `status`、`final` はコアが流さないこと
- `cores/cline/AGENTS.md`（Step 1）: ブリッジの `event` の項目
- `agentflow/src/agentflow/common/docs/run-records.md`、`agentflow-workflows/docs/runs.md`（Step 1）: `events.jsonl` の項目と `runs show` の表示
- `agentflow-workflows/src/agentflow_workflows/AGENTS.md` の「書き方の約束」、`minimal_agent/AGENTS.md`、`todo_runner/AGENTS.md`、`todo_detail_runner/AGENTS.md`、`_plugin/workflow-tools/skills/agentflow-cli/SKILL.md`（Step 2）: `--show`

## 進め方

- **実行主体**: メインのエージェントが `steps` の順に進める。
- [agentflow-connectors](../agentflow-connectors.md) も claude コアを触るが、変える場所が違うので順序は問わない。同時には進めない。
