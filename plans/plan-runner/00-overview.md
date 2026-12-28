---
type: Plan
status: implementing-in-progress
steps: # 上から実行順
  01-full-access: done
  02-approval: done
  03-plan-runner: in-progress
  04-dogfood-refactor: todo
  05-dogfood-feature: todo
  99-wrap-up: todo
---

# プランを作成から完了まで進めるワークフロー 実装プラン - 概要

## 要件

- `agentflow-workflows plan_runner "<依頼>"` の 1 回の起動で、プランの作成、レビュー、全ステップの実装、最後の報告まで進む。「StepN を行って」を毎回打たなくてよい。
- agentflow のエージェントが、普段の Claude Code と同じように、スキル、シェル、`CLAUDE.md`、フック、サブエージェントを使える。
- 途中の判断は、選択肢付きの質問でユーザーに聞く。必ず止まるのは「プラン本文の承認」と「プランの削除」の 2 か所だけ。
- 題材が決まっていない依頼（「新機能を提案して」）も、提案、選択、プラン、実装とつながる。
- 途中で切れても、同じプランを指定して起動し直せば続きから進む。手で書いた既存のプランも引き取れる。

対象外:

- claude 以外のコアで、スキルとシェルを使えるようにすること。コアごとに許可の仕組みが違うので、claude で使えると分かってから、コアごとに別のプランにする。それまでは、対応していないコアを選ぶと起動時に理由を出して止まる。
- push、PR の作成。複数のプランの同時進行。
- プランの書き方のルール（アンブレラの `plans/guides/`）の変更。

## 流れ

```mermaid
flowchart TD
    A[依頼] --> B{題材は決まっている？}
    B -->|いいえ| C[propose: 候補を出す] --> Q1[/質問: どれを作るか/] --> D
    B -->|はい| D[write: プランを書く]
    D --> E[review: 1 回だけ見る] --> D2[write: 指摘を直す] --> Q2[/承認: プラン本文/]
    Q2 -->|直す| D2
    Q2 -->|承認| F[execute: 作業単位を 1 つ進める]
    F <-->|判断が要る| Q3[/質問/]
    F -->|次の作業単位・ステップ| F
    F -->|全部完了| G[review: 全体の差分] --> H[finish: 最後のステップと報告]
    H --> Q4[/承認: プランの削除/] --> I[終わり]
```

四角は、毎回新しいセッションで動くエージェント。どれを呼ぶかと、承認を待つことは、アプリ（`plan_runner`）が決める。

## 実装ステップ

1. [01-full-access.md](01-full-access.md) — コア: スキル・シェル・`CLAUDE.md` などを使える権限 `full` を足す
2. [02-approval.md](02-approval.md) — コア: 時間切れで先に進まない「承認」を足す
3. [03-plan-runner.md](03-plan-runner.md) — ワークフロー `plan_runner` を作る
4. [04-dogfood-refactor.md](04-dogfood-refactor.md) — ドッグフーディング 1: 易しい題材（設定の整理）を最初から最後まで通す
5. [05-dogfood-feature.md](05-dogfood-feature.md) — ドッグフーディング 2: 新機能の提案から実装まで。途中での再開も試す
6. [99-wrap-up.md](99-wrap-up.md) — 報告事項と完了記録

## 主要な決定事項

| 決定                                                                                                                                                                                      | 理由                                                                                                                                 |
| ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| agentflow を拡張し、その上のワークフローとして作る                                                                                                                                        | 実行記録、質問、費用と時間の上限、利用上限の待ち、モデルの切り替えがすでにある。足りないのはスキルとシェルだけで、SDK には設定がある |
| 今ある `read-only`・`workspace-write` は変えず、3 つ目の権限 `full` を足す                                                                                                                | `todo_runner` などは、シェル無しで再現できることを前提にしている                                                                     |
| 段階を進めるのはアプリ。エージェントは 1 回に 1 つの役だけをする                                                                                                                          | 文脈が毎回新しくなり、承認を飛ばす・途中でやめるといった判断をエージェントに任せずに済む                                             |
| ステップの進み具合はプランのファイル（`status`・`steps`・作業単位）から読む。それだけでは分からないこと（レビューの済み・未済、承認、開始コミットなど）は、アプリがプランごとの記録に持つ | 手で書いたプランも引き取れる。`status` では、レビューの前か後か、承認されたかを区別できない                                          |
| プランのルールはプロンプトに写さず、作業先の `plans/AGENTS.md` を読ませる                                                                                                                 | ルールの正本を 1 つに保つ。同じルールの `plans/` があれば、`tools` や `agent-compat` でも使える                                      |
| 今のブランチと作業ツリーで動かす。コミットはエージェントが `committing` スキルで行う                                                                                                      | 今の運用と同じ。`--commit` はフックを飛ばすコミットなので使わない                                                                    |

## 変更/新規ファイル一覧

### 新規

- `agentflow-workflows/src/agentflow_workflows/plan_runner/`
- `agentflow-workflows/dogfood/findings/`（ドッグフーディングの結果）
- `agentflow/src/agentflow/cores/claude/shell_guard.py`（`full` の禁止コマンドの判定）

### 変更

- `agentflow/src/agentflow/common/`（`interface.py`・`run.py`・`ask.py`・`loop.py`・`run_record.py`・`fake_core.py` とテスト・文書）
- `agentflow/src/agentflow/cores/claude/`（`core.py` とテスト・文書）、`cores/AGENTS.md`・`cores/test_core_contract.py`
- `agentflow-workflows/`（`entries.py`・`command.py`・`asks.py`・`runs.py`・`conftest.py`・`test_contract.py`・`config.example.toml`・文書）
- `docs/coding-conventions.md`、`README.md`、`plans/AGENTS.md`、`_plugin/workflow-tools/skills/agentflow-cli/SKILL.md`

ドッグフーディングの題材が変えるファイルは、それぞれの題材のプランに書く。

## ルール更新ポイント

- `docs/coding-conventions.md` の 4（Step 1）: `full` を使ってよい条件と、「リポジトリ全体を渡さない」の例外
- `agentflow/src/agentflow/cores/AGENTS.md`・`cores/claude/AGENTS.md`（Step 1）: `full` の契約と挙動
- `agentflow/src/agentflow/common/docs/ask.md`（Step 2）: 承認の仕様
- `agentflow-workflows/docs/workflows.md`・`README.md`、ルートの `README.md`、`plans/AGENTS.md`、`agentflow-cli` スキル（Step 3）: `plan_runner` の使い方

## 進め方

- **実行主体**: Step 1〜3 はメインエージェントが順に進める。Step 4・5 は、できた `plan_runner` に進めさせ、メインエージェントは起動・質問の取り次ぎ・採点をする。
