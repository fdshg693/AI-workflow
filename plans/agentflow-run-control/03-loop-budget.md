---
type: Plan Step
---

# Step 3: 反復ループに実行全体の上限を足す

> [02-shared-parts.md](02-shared-parts.md) の `budget.py` を使う。

## やること

`--max-total-cost-usd` と `--max-total-minutes` を足す。次の反復の記録を始める前（`begin_iteration` より前）に判定し、超えるなら `max_cost` か `max_minutes` で止める。

- 費用: 使った額に、1 回の呼び出しの上限（claude の `max_budget_usd`）を足して、全体の上限を超えるなら始めない。
- 時間: 起動からの時間が上限に達していたら始めない。動いている呼び出しは途中で止めない。
- 止めたときの画面は `max_iterations` と同じ形にし、残りのタスクと再開の方法も出す。
- 最後の検証の修正反復（`--fix-final-verify`）の前にも判定する。超えるなら修正を見送ってその旨を出し、`all_done` のまま終わる。

## 読むべきファイル・実行推奨Grep

**判定を入れる場所を確かめるため（優先度: 高）**

- 読む: `agentflow/src/agentflow/common/loop.py` の `LoopOptions` と `_Loop` の `run`・`_fix_and_finish`・`_limit_reached`
- 読む: `agentflow-workflows/src/agentflow_workflows/todo/handoff.py` — `prepare` が `NEXT.md` を空にする

**断る条件を決めるため（優先度: 高）**

- 読む: `agentflow/src/agentflow/common/config.py` の `_component`・`resolve_component` — `allowed_models` を省くと、カタログの全コアが「使いうるコア」に入る
- 読む: `agentflow-workflows/src/agentflow_workflows/command.py` の `check_args`・`core_names`・`run_todo_loop`

**終わり方を足す場所を漏らさないため（優先度: 高）**

- Grep: `max_iterations|StopReason|stop_reason` を `agentflow/` と `agentflow-workflows/` で

## 触るファイル

### 変更

- `agentflow/src/agentflow/common/interface.py` — `Core` に、上限の設定から「1 回の呼び出しの費用の上限」を返すメソッドを足す。既定は `None`（分からない）
- `agentflow/src/agentflow/cores/claude/core.py`、`agentflow/src/agentflow/common/fake_core.py` — `max_budget_usd` を返す
- `agentflow/src/agentflow/common/loop.py` — `LoopOptions` の項目と `_Loop` の判定
- `agentflow/src/agentflow/common/run_record.py` — `StopReason` に `max_cost`・`max_minutes`
- `agentflow-workflows/src/agentflow_workflows/command.py` — 引数と、起動時に断る処理
- `agentflow-workflows/src/agentflow_workflows/{todo_runner/todo_runner,todo_detail_runner/todo_detail_runner}.py` — `main()` で、タスクごとにモデルが変わるかを渡す
- `agentflow-workflows/src/agentflow_workflows/auto_refactor/settings.py` — `call_cap` が同じメソッドを使う
- テスト: `test_loop_endings.py`、`test_loop.py`、`test_claude_core.py`、`test_command.py`、`test_contract.py`
- 文書: 「ルール更新ポイント」のとおり

## 決定事項・注意点／落とし穴

| 決定                                                                                                                                                                                                                                    | 理由                                                                                                                                                                                                                                                           |
| --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 判定は `begin_iteration` と `prepare` の前にする                                                                                                                                                                                        | `prepare` の後で止めると、`NEXT.md` の引継ぎが消え、空の反復の記録も残る                                                                                                                                                                                       |
| 1 回の上限には、使いうるコンポーネントの中で一番大きい値を、起動時に決めて使う                                                                                                                                                          | `prepare` の前には、次がどのコンポーネントか分からない。少し早めに止まることはある。1 回の上限は SDK が判定するので、その超過の分だけは全体も超えうる                                                                                                          |
| 使いうるコアは、`todo_runner` では実際に使う 1 つだけ、`todo_detail_runner` では「許すモデル」と「タスクに model が無いときに各コンポーネントで決まるモデル（`--model` を含む）」を合わせて決める。1 回の上限の最大値も同じ集合から取る | `todo_runner` のモデルは途中で変わらない。`allowed_models` で検査されるのはタスクの model だけで、`--model` と `components.<c>.model` はその外でも使える。既存の `core_names()` で決めると、カタログに codex があるだけで、claude で動かす実行まで断ってしまう |
| 額が分からない回（タイムアウトなど）は、1 回の上限まで使ったと数える                                                                                                                                                                    | `auto_refactor` と同じ。少なく数えて超えるのを防ぐ                                                                                                                                                                                                             |
| 1 回の上限より小さい `--max-total-cost-usd` は、起動時に断る                                                                                                                                                                            | 1 回も動けない。見本の `max_budget_usd` は 5.0 なので、起こりやすい。両方の値と、設定を下げる方法を出す                                                                                                                                                        |
| 引数は CLI だけに置き、`config.toml` のキーは増やさない                                                                                                                                                                                 | 実行ごとに決める値。`[workflows.*]` の上限は整数の必須キーだけで、任意のキーを足すには設定の仕組みから変える必要がある                                                                                                                                         |

- 全完了したかを先に見る。最後のタスクで上限に達しても `all_done` にする。
- 起動時点で全完了なら、今と同じく何も呼ばずに `all_done` で終わる。最初の判定（使った額 0・経過 0 分）で止まることは無い。
- `RunRecorder.start()` の上限の型は整数だけなので、小数も受け取れるように広げる。
- `meta.json` の `limits` には、指定したときだけ新しいキーを足す。常に足すと、既存の記録のテストが変わる。
- `LoopOptions` を直接作るコードのために、費用の上限だけを渡して 1 回の上限を渡さない組み合わせは `LoopOptions` が断る。
- 時間は時計の時刻で測る。Mac が眠っていた間も入る。
- `auto_refactor` は、今も `max_budget_usd` を持つコア（claude）だけを受け付ける。メソッドを通しても、断るときの文は変えない。

## ルール更新ポイント

- `agentflow/src/agentflow/cores/AGENTS.md`: 新しいメソッドと、返すのが claude だけである理由
- `agentflow/src/agentflow/common/docs/run-records.md`: `stop_reason` の一覧と `limits`
- `agentflow/src/agentflow/common/docs/commit-and-verify.md`: 修正反復を足さない条件
- `agentflow-workflows/src/agentflow_workflows/todo_runner/AGENTS.md`、`todo/AGENTS.md`: 中断の条件
- `_plugin/workflow-tools/skills/agentflow-cli/SKILL.md`: 「上限」の項に 2 つの引数、`stop_reason` の表に 2 行。使える版の番号も書く
- `agentflow-workflows/dogfood/backlog.md`: 「ワークフロー全体のコスト上限」を「済」へ

## 作業単位

- [x] コアの新しいメソッドと、`auto_refactor` の `call_cap` の載せ替え
- [x] ループの判定・2 つの引数・起動時に断る処理と、文書
- [ ] スキルと backlog

確認:

- `test_loop_endings.py` に、`max_cost`・`max_minutes`・上限で修正反復を見送る場合を足す。既存の期待値は変えない。
- `todo_runner` は、カタログに codex があっても claude で動くなら起動でき、`--model` に codex を選ぶと断ること。`todo_detail_runner` は、`allowed_models` に codex があれば断り、`allowed_models` が claude だけでも `--model` か `components.execute.model` が agy なら断ること。
- `settings.py` を変えるコミットの前に、概要の「クローンでの検査」を通す。
- 2 つのランナーの `--help` に、引数の意味と断る条件が出ること。

## 進め方

- **実行主体**: メインエージェント。
