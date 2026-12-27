---
type: Plan Step
---

# 最後のステップ: 報告と削除の確認

手順は [plan-execution.md「完了後の後片付け」](../../../plans/guides/plan-execution.md#完了後の後片付け最後のステップ)。

## 報告事項

- [x] `agent_failed` で止まると（`--wait` のやり直しを見送って `max_cost`・`max_minutes` で止まったときも）、`prepare` が空にした `NEXT.md` の引継ぎは、次の起動に渡らない（今からある動き。中身は記録の `before/` に残る） → `agentflow-workflows/dogfood/backlog.md`
- [x] Windows では、agy と copilot_cli のコアが孫プロセスを止めない（今からある動き） → ルールに追記済み: `agentflow/src/agentflow/cores/AGENTS.md`。直す予定は無い
- [x] copilot_cli のコアは、正常終了のときにグループへ SIGKILL を送らないので、孫プロセスが残りうる（今からある動き。再現は試していない） → `agentflow-workflows/dogfood/backlog.md`
- [x] 本物の利用上限での `--wait` は未確認 → `agentflow-workflows/dogfood/backlog.md`
- [x] `RESULT.json` の聞き直しが要るかは、`todo_detail_runner` の記録が増えてから数える → `agentflow-workflows/dogfood/backlog.md`
- [x] `common/loop.py`（648 行）と `agentflow-workflows` の `command.py`（510 行）が 500 行を超え、解析の `large-file` の指摘が 1 件ずつ増えた → 分ける。次に選択肢を足すときに先に行う: `agentflow-workflows/dogfood/backlog.md`

## 完了記録

- **完了範囲**: 要件はすべて実装した。
  - agy コアが、終わった後に子孫のプロセスを残さない（`9c69d3f`）。
  - 待ち方・上限の判定・JSON の受け取りを共通層に移し、`auto_refactor` を載せ替えた（`9f0153a`・`84f6d81`）。
  - todo 系の 2 つに `--max-total-cost-usd`・`--max-total-minutes`（`e6a0086`・`5451478`）と `--wait`（`eca1e9f`・`98969f6`）を足した。
- **検証結果**: 2026-12-28 に全テストを流し、すべて成功（agentflow のコア 249 件、共通層 255 件、agentflow-workflows 310 件、`auto_refactor` 245 件）。本物の利用上限での `--wait` は未確認。
- **計画との差分**: [Step 4](04-loop-wait.md) の「実行中に判明した変更」のとおり。Step 1〜3 に、記録した差分は無い。
