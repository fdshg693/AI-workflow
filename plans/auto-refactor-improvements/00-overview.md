---
type: Plan
status: implementing-in-progress
steps: # 上から実行順
  01-report-and-list: done
  02-leaked-processes: done
  03-review-followup: done
  04-test-inputs: done
  05-measure: in-progress
  99-wrap-up: todo
---

# 自動リファクタの仕組みの改善 実装プラン - 概要

移動元: アンブレラの `plans/auto-refactor-improvements/`（`13016b1` まで。それより前の履歴はアンブレラにある）

## 要件

- `report.md` と `auto-refactor list` だけで、破棄の経緯・守りの薄さ・残っている成果が分かる。
- テストが残したサーバーを、テストの実行ごとに片付ける。
- 前の回のレビューの指摘を、直さないまま採用しない。指摘された文書は、仕様に無くても直せる。
- 足すテストが、実際には届かない入力の振る舞いを固定しない。

範囲は 2026-12-26 にユーザーが決めた。元の一覧: [rough/01-initial-idea.md](rough/01-initial-idea.md)

対象外（ラフ案に残す）: 「破棄の無駄」と「採用の判定が甘いところ」の残りの行、人や別の AI が書いたリファクタの検査。

以下、`{AR}` は `workflow/agentflow-workflows/src/agentflow_workflows/auto_refactor`。

## 実装ステップ

1. [01-report-and-list.md](01-report-and-list.md) — 記録と表示の 6 件（課金なし）
2. [02-leaked-processes.md](02-leaked-processes.md) — 残ったプロセスの片付け（課金なし）
3. [03-review-followup.md](03-review-followup.md) — 前の回の指摘への回答と、文書の編集範囲の追加
4. [04-test-inputs.md](04-test-inputs.md) — 届く入力だけを固定させるプロンプト
5. [05-measure.md](05-measure.md) — `trial` と小さな `run` で 1 回だけ測る（**課金あり。開始前に了承を得る**）
6. [99-wrap-up.md](99-wrap-up.md) — 報告事項と完了記録

## 主要な決定事項

| 決定                                                                                     | 理由                                                                                                                                                                                      |
| ---------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 残ったプロセスは、プロセスグループではなく環境変数の目印で探して止める（ラフ案から変更） | 残っていた `learning.py ... _serve` は `start_new_session=True` で起動し、自分から別のグループへ移る。グループごと止めても残る。目印なら見つかることを、この Mac で確かめた（2026-12-26） |
| 前の回の指摘は、いまある「確認事項」の仕組みで答えさせる                                 | 答えの漏れは `parse_review` が弾き、`ok: false` が 1 つでもあれば不採用になる。新しい判定を足さずに済む                                                                                   |
| 編集してよい範囲に後から足すのは、レビューが `blocker` で指した既存の `.md` だけ         | コードを足すと、守りの強さを測っていない関数を変えられてしまう                                                                                                                            |
| Step 3 と 4 をまとめて、Step 5 で 1 回だけ測る                                           | 課金を抑える。Step 3 は `trial`、Step 4 は `run` で見るので、悪くなったときの原因も分けられる                                                                                             |

## 変更/新規ファイル一覧

### 新規

- `{AR}/trials/pyinspect/` に見本の差分 2 つ

### 変更

- `{AR}/` の `cycle.py`・`campaign.py`・`state.py`・`report.py`・`cli.py`・`workspace.py`・`proc.py`・`testing.py`・`plan.py`・`trial.py`・`scope.toml`
- `{AR}/prompts/` の `review.md`・`test.md`・`spec.md`
- `{AR}/trials/pyinspect/case.json`
- `{AR}/tests/` の `test_campaign.py`・`test_loop_parts.py`・`test_parts.py`・`test_cli.py`・`test_trial.py`・`conftest.py`
- `{AR}/README.md`・`{AR}/AGENTS.md`
- `maintenance/docs/auto-refactor.md`
- `maintenance/plugin/skills/running-auto-refactor/SKILL.md`

## ルール更新ポイント

- `maintenance/docs/auto-refactor.md` の「限界」と `running-auto-refactor` スキルの監査の手順から、直した問題を補っていた記述を外す（Step 1・3）。
- 同じ文書の「測った品質」を、測った版で書き換える（Step 5）。
- `{AR}/AGENTS.md` の「規則」に、子プロセスの片付けと、前の回の指摘の扱いを足す（Step 2・3）。

## 進め方

- **実行主体**: メインのエージェントが `steps` の順に進める。
- Step 1〜4 は、それぞれ最後の作業単位をコミットする前に、`agentflow-workflows` の全テストと、**変更を当てたクローンでの確認**を通す。規則（`{AR}/AGENTS.md`）は「コミットの前」だが、1 回に数分かかるので、ステップの途中の作業単位では全テストだけを通し、ポインタを更新する前にまとめて確かめる。`just auto-refactor create <id>` で作ったクローンに、**アンブレラが記録している `workflow` のコミットからの差分**（コミット済みの前の作業単位と、未追跡の新規ファイルも含む）を `git apply` し、`just auto-refactor test <id>` と `measure <id>`、`{AR}/scope.toml` の `checkpoint` のコマンドを流す。課金は無い。終わったら `remove <id>` で消す。
- コミットは `workflow`（このプランを含む）、アンブレラ（ポインタ・`maintenance/`）の 2 段階。`agent-compat` に別の作業の変更があるので、混ぜない。
- [agentflow-connectors](../agentflow-connectors.md) も `{AR}/AGENTS.md`・`test_campaign.py`・`test_loop_parts.py` を変える。内容は独立しているので順番は問わないが、同時には進めない。
