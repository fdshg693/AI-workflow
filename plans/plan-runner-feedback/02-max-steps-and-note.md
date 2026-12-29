---
type: Plan Step
---

# Step 2: `--max-steps` と `--note`

## やること

- **`--max-steps N`**: この起動で N 個のステップを終えたら、続きのコマンドを出して終了コード 0 で止まる。
- **`--note "<文>"`**: `--plan` に添える補足（「main へは入れない」など）を、全部の役の指示文と承認の文に載せる。

## 読むべきファイル・実行推奨Grep

**止め方を足す所を決めるため（優先度: 高）**

- 読む: `agentflow/src/agentflow/common/loop.py` — `LoopHooks`、`_iterate`、`_limit_reached`、`_stopped_by_prepare`（0 を返すと `all_done` になる）
- 読む: `agentflow/src/agentflow/common/run_record.py` の `StopReason`
- Grep: `awaiting_approval`（`agentflow/`・`agentflow-workflows/`） — 停止理由を足すときに直す所の見本

**数え方と補足の保存のため（優先度: 高）**

- 読む: `plan_runner/plan_runner.py` の `apply_execute`・`finished`・`remaining`・`open_record`・`main`
- 読む: `plan_runner/record.py` — 項目を足しても古い記録を読めること（既定値を付ける）

## 触るファイル

- `agentflow/src/agentflow/common/loop.py` — 完了ではないが正常に止めるためのフックと、その終わり方。docstring（`remaining_message` を呼ぶ場面、`run_loop` の終了コードと 1 回の順序）も直す
- `agentflow/src/agentflow/common/run_record.py` — 停止理由 `max_steps`
- `agentflow/src/agentflow/common/test_loop_endings.py`、`AGENTS.md`、`docs/run-records.md`
- `plan_runner/` の `plan_runner.py`・`record.py`・`prompts.py`・`AGENTS.md`・`test_plan_runner.py`・`test_stage.py`
- `agentflow-workflows/docs/workflows.md`

## 決定事項・注意点／落とし穴

| 決定                                                                                    | 理由                                                                                                   |
| --------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------ |
| 停止理由を新しく `max_steps` にする                                                     | `all_done` にすると、プランが完了したと取り違える                                                      |
| 数えるのは、この起動の `unit` の役の前後で `done` に変わったステップだけ                | 起動時との差で数えると、`steps` の無いプランを `revise` が書き換えたときに、前に済んでいた分まで数える |
| 判定は各反復の最後、`finished` の後・停滞の判定の前に行う                               | 反復の上限の回にちょうど終えても、`max_iterations`（終了コード 1）にならない                           |
| `--verify` が失敗している間は止まらず、直してから止まる                                 | 壊れた状態を「予定どおり」として返さない                                                               |
| 最後の実装ステップを終えたときも止まる。全体のレビューと報告は次の起動で行う            | 「N ステップで止まる」を例外なく守る                                                                   |
| `--max-steps` は記録に残さず、起動ごとに指定する。続きのコマンドには付けて表示する      | 起動ごとの区切りの指定なので。付けて表示すれば、同じ刻みで続けられる                                   |
| `--note` は記録に残し、続きの起動でも効かせる。もう一度渡したら置き換え、空文字なら消す | 毎回のセッションは新しく、渡し忘れると注意が消えるため                                                 |
| `--note` は `--plan` と一緒のときだけ使える                                             | 依頼から始めるなら、依頼の文に書ける                                                                   |
| `--note` を変えても、承認は取り直さない                                                 | 承認するのも補足を渡すのも起動者                                                                       |
| `--max-steps` は 1 以上の整数だけを受け付け、ほかは起動時にエラーにする                 | 0 や負数を「無制限」と読ませると、書き間違いで最後まで進む                                             |
| `max_steps` で止まった回には `stop.json` を書かない                                     | エージェントを呼ばずに止まった回のための記録なので。`runs.py` の `STOP_REASONS` も変えない             |

- 承認待ち・進められないステップ・組み替えは、数に入らない。`--max-steps` があっても、承認の期限切れは今までどおり終了コード 3。
- 補足に「フォルダは消さない」と書かれても、削除の承認は今までどおり聞く。承認の文に補足を載せて、起動者が気づけるようにする。
- 記録の `find` は、終わっていない記録だけを続きとする。`max_steps` で止まった記録は終わっていない扱いのままにする。

## ルール更新ポイント

- `common/AGENTS.md`: `LoopHooks` の項目の表に、足したフックの行を足す
- `common/docs/run-records.md`: 停止理由の一覧と、続きの案内を出す場合の列挙に `max_steps` を足す
- `plan_runner/AGENTS.md`: 「判定の決まり」に数え方、「プランごとの記録」に補足を足す
- `docs/workflows.md`: `plan_runner` の節に 2 つのオプションと使いどころを書く

## 作業単位

- [x] `agentflow`: 正常に止めるフックと停止理由、テスト、`AGENTS.md`・`run-records.md`
- [x] `plan_runner`: `--max-steps`、テスト、文書
- [x] `plan_runner`: `--note`、テスト、文書

## 進め方

- **実行主体**: メインエージェント。
- 検証（アンブレラのルートから。2 つは並行に流してよい）: `uv run --directory workflow/agentflow pytest src` と、Step 1 と同じコマンド。共通層を変えるので、最後に `auto_refactor` を含む `agentflow-workflows` の全テストも 1 回流す。

## 実行中に判明した変更

- 止めるフックの名前は `LoopHooks.planned_stop`。
- `agentflow` の検証は `src` を指定する。省くと、手元の `logs/`（gitignore 済み）に残った Codex のプラグインのテストまで集めて失敗する。
