---
type: Plan
status: implementing-in-progress
steps: # 上から実行順
  01-handwritten-plans: done
  02-max-steps-and-note: done
  03-skill-and-feedback: in-progress
  99-wrap-up: todo
---

# plan_runner に届いた FB への対応 実装プラン - 概要

## 要件

`skill-tools feedback list` に出る未対応の FB 5 件（2026-12-28。どれも、手書きのプランを `plan_runner --plan` で 1 ステップ進めた実行 `20261228T230946Z-plan_runner-d6ca` から）を、対応するか、理由を付けて対応しないと決めて、全部閉じる。

| FB         | 内容                                                                          | 扱い                                                       | ステップ |
| ---------- | ----------------------------------------------------------------------------- | ---------------------------------------------------------- | -------- |
| `767c0533` | 作業先の `.claude/rules` を編集できず、ルール更新のあるステップが質問で止まる | 指示文と文書で対応。許可する設定は作らない（下の決定事項） | 01       |
| `37fecd3d` | `steps` の最後の要素が実装されないことを警告しない                            | 承認の文で知らせる                                         | 01       |
| `fee987a3` | `steps` の値、近くの `AGENTS.md`、`steps` が無いときの形が伝わらない          | 指示文に載せ、起動時に足りない形を表示する                 | 01       |
| `3467b5da` | 1 ステップで止める指定と、`--plan` に添える補足が無い                         | `--max-steps N` と `--note` を足す                         | 02       |
| `bf9de461` | 手書きのプランを渡す前の準備が、使い方スキルに無い                            | 01・02 の後の動きに合わせてスキルに書く                    | 03       |

- 対象外: クラウドに届いた FB（この端末に AWS CLI が無く、2026-12-29 の時点で読めていない。有無も不明）。`feedback add` への要望 `43cf454b` は、tools の `skill-tools-1-0` プランが持つ。

## 実装ステップ

1. [01-handwritten-plans.md](01-handwritten-plans.md) — 手書きのプランを引き取るときの、指示文・表示・承認の文を直す
2. [02-max-steps-and-note.md](02-max-steps-and-note.md) — ステップ数で正常に止める `--max-steps` と、補足を渡す `--note`
3. [03-skill-and-feedback.md](03-skill-and-feedback.md) — 使い方スキルを更新し、FB 5 件を解決済みにする
4. [99-wrap-up.md](99-wrap-up.md) — 報告事項と完了記録

## 主要な決定事項

| 決定                                                                             | 理由                                                                                                                                                                                                                                                                                       |
| -------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `.claude/rules` だけを許可する設定は作らない                                     | Claude Code は保護パス（`.claude/` など）を、設定の許可ルールより先に検査するので、`Edit(.claude/**)` を足しても通らない（[公式の説明](https://code.claude.com/docs/en/permission-modes#protected-paths)、2026-12-29 確認）。通すには `bypassPermissions` が要り、ほかの安全確認まで外れる |
| 止める指定は `--max-steps N` だけにし、`--until <step>` は作らない               | FB の用途（1 ステップ = 1 ブランチ）は `--max-steps 1` で足りる。ステップ名の指定は、組み替えで名前が変わると合わなくなる                                                                                                                                                                  |
| プランのルールは今までどおり指示文に写さず、例外は `steps` の値の 1 行だけにする | 値はアプリ（`plan_file.STATES`）が解釈する契約で、作業先のルールではない。文は `STATES` から作り、二重に持たない                                                                                                                                                                           |

## 変更/新規ファイル一覧

### 新規

- なし

### 変更

- `agentflow-workflows/src/agentflow_workflows/plan_runner/` の `prompts.py`・`plan_file.py`・`plan_runner.py`・`record.py`・`AGENTS.md` と、`test_*.py`
- `agentflow/src/agentflow/common/` の `loop.py`・`run_record.py`・`AGENTS.md`・`docs/run-records.md`・`test_loop_endings.py`
- `agentflow-workflows/docs/workflows.md`
- `_plugin/workflow-tools/skills/agentflow-cli/SKILL.md`

## ルール更新ポイント

- `plan_runner/AGENTS.md`（Step 1・2）、`common/AGENTS.md`・`common/docs/run-records.md`（Step 2）。内容は各ステップを参照。新しいルールファイルは作らない。

## 進め方

- **実行主体**: メインのエージェントが `steps` の順に進める。同じファイルを続けて変えるので、並行にしない。
- コミットは `workflow/` の中で行い、アンブレラのポインタはステップの完了時に更新する。版は pre-commit が上げるので、手で上げない。
- テストはどれも実 API を呼ばない。実際に起動して確かめる場合は課金されるので、先にユーザーの了承を得る。
