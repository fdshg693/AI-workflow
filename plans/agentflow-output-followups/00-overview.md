---
type: Plan
status: implementing-in-progress
steps: # 上から実行順
  01-minimal-agent-limit: done
  02-agy-input: done
  03-copilot-text: done
  04-tool-result: done
  05-tool-result-cores: done
  99-wrap-up: paused # 削除してよいかの返事待ち
---

# agentflow の出力に残った課題 実装プラン

## 要件

[ラフプラン](rough/01-remaining.md)の 4 件をすべて片付ける。

- `minimal_agent` が、ファイルを読む質問に claude で答えられる。
- agy のツール呼び出しも、何に対して呼んだか（ファイルなど）が画面と記録で分かる。
- copilot の発話が、断片ごとではなく 1 つの応答ごとに 1 件で出る。途中で止まった回の本文は、画面からも記録からも消えない。
- `--show` の 3 つ目の値で、ツールの結果も見られる。`final` と `tools` の表示は変えない。
- 対象外: `auto_refactor` の画面（自前の表示を持つ。記録には自動で届く）、`minimal_agent` の途中経過の記録（実行記録を持たない）、秘密情報の伏せ字。

## 実装ステップ

1. [01-minimal-agent-limit.md](01-minimal-agent-limit.md) — `minimal_agent` のターンの上限を上げる
2. [02-agy-input.md](02-agy-input.md) — agy のツールの入力を渡す
3. [03-copilot-text.md](03-copilot-text.md) — copilot の発話をまとめる
4. [04-tool-result.md](04-tool-result.md) — ツールの結果のイベント・記録・`--show results`（claude まで）
5. [05-tool-result-cores.md](05-tool-result-cores.md) — 残りのコアでツールの結果を流す
6. [99-wrap-up.md](99-wrap-up.md) — 報告事項と完了記録

1〜3 は互いに独立。4 と 5 は優先度が低いので最後に置いた。3 の後で止めても、壊れたものは残らない。

## 主要な決定事項

| 決定                                                                              | 理由                                                                                                                                     |
| --------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| `minimal_agent` の `max_turns` は 5 に上げる                                      | 1 ではツールを 1 回使った時点で止まる。5 なら 2 ターンで答えたことを確認済み。1 ターンで答える質問の費用は変わらず、暴走は金額で止まる   |
| agy は実機を待たずに、公式ドキュメントの項目名で実装する                          | ラフプランの時点では項目名が不明だったが、[Headless mode](https://antigravity.google/docs/cli/headless) に実例付きで載っている（Step 2） |
| ツールの結果は、500 文字までの 1 行に縮めて、画面と `events.jsonl` の両方に入れる | `--show` で変わるのは画面だけ、という今の決まりを保つ。後から調べるために課金して走らせ直さずに済む                                      |
| 新しい値の名前は `results`。`tools` の表示に結果の行を足したもの                  | 何が増えるかが名前で分かる                                                                                                               |

ツールの結果を記録すると、エージェントが読んだファイルの一部が `events.jsonl` に残る。セッションの全文には元から残っており、ログは gitignore 済みなので、増える危険は小さいとみた。

## 変更/新規ファイル一覧

### 新規

なし

### 変更

- `agentflow/src/agentflow/common/` の `interface.py`・`run.py`・`run_record.py` とテスト（Step 4）
- `agentflow/src/agentflow/cores/` の `core.py` とテスト: agy（Step 2・5）、copilot（Step 3・5）、claude（Step 4）、codex・cursor・copilot_cli・cline（Step 5。cline は `bridge/lib/runner.mjs` も）
- `agentflow-workflows/config.example.toml` と `test_config.py`（Step 1）
- `agentflow-workflows/src/agentflow_workflows/` の `command.py`・`runs.py` とテスト（Step 4）
- ドキュメントとスキル（下）

## ルール更新ポイント

- `cores/agy/AGENTS.md`（Step 2）、`cores/copilot/AGENTS.md`（Step 3）の「挙動」
- `common/interface.py` の docstring と `cores/AGENTS.md` の「契約」（Step 4）: ツールの結果の渡し方
- `common/docs/run-records.md`、`agentflow-workflows/docs/runs.md`（Step 4）: `events.jsonl` の項目と `runs show` の表示
- `minimal_agent`・`todo_runner`・`todo_detail_runner` の `AGENTS.md`、`_plugin/workflow-tools/skills/agentflow-cli/SKILL.md`（Step 4）: `--show results`
- codex・cline・copilot_cli・agy の `AGENTS.md`（Step 5）: 結果の出し方がほかと違う点

## 進め方

- **実行主体**: メインのエージェントが `steps` の順に進める。
- 検証はアンブレラのルートで行う。次の 3 つは互いに独立なので同時に流す。各ステップでは、変えた側だけでよい。
  - `uv run pytest workflow/agentflow`
  - `uv run --directory workflow/agentflow-workflows pytest --ignore src/agentflow_workflows/auto_refactor`
  - `pnpm --filter agentflow-cline-bridge test`
- `auto_refactor` のテストは時間がかかるので、共通層を変え終わる Step 4 の最後に 1 回だけ流す。イベントの記録を使うため。
- 実モデルの確認は課金がある。回数は各ステップに書いた。合計は claude（haiku）3 回、copilot_cli 1 回、agy 1 回（Step 5。Step 2 の確認の 2 回は済み）。
- `agentflow-workflows` の版は、コミット時のフックが上げる。スキルに書く「<版> 以降」は、上がった後の値に合わせる。
