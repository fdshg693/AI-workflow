---
type: Plan Step
---

# 最後のステップ: 報告と削除の確認

手順は [plan-execution.md「完了後の後片付け」](../../../plans/guides/plan-execution.md#完了後の後片付け最後のステップ)。

## 報告事項

- [x] claude 以外のコアでも `full` を使えるようにする（プラン作成時に対象外にした） → 別のプランへ: [full-access-other-cores](../full-access-other-cores/rough/01-initial-idea.md)（ラフプラン。codex で先に決めることも写した）
- [x] `full` の実行では、呼び出しのたびに利用者の通知のフックが動く → 報告のみ。うるさいときの消し方は `agentflow/src/agentflow/cores/claude/AGENTS.md` の `full` の節に記載済み
- [x] 自分の `config.toml` に `[workflows.plan_runner]` が無いと `plan_runner` は起動しない（Step 3）。この端末は Step 4 で追記した。ほかの端末ではまだ要る → 報告のみ。使う人への説明は `agentflow-cli` スキルに記載済み
- [x] Windows では、変更の前から agentflow のテスト 26 件と agentflow-workflows のテスト 4 件が失敗する（Step 3） → 別のプランへ: [windows-tests](../windows-tests.md)（流し直して、件数が同じことと原因を確かめて写した）
- [x] Windows では、`auto_refactor` のテストは `fcntl` が無くて多くが失敗し、途中で止まって終わらないこともある（Step 5） → 別のプランへ: [windows-tests](../windows-tests.md)

## 完了記録

- 完了した範囲: 権限 `full`、時間切れで進まない承認、ワークフロー `plan_runner`、使い方の文書とスキル。対象外（claude 以外のコア、push と PR の作成、プランの書き方のルールの変更）には手を付けていない。
- 検証: `plan_runner` で 2 件を依頼からプランの削除まで通した（$8.13 と、止めた 1 回の額を除いて $7.35）。途中で止めての再開も確かめた。どちらも `workflow/` の中の題材で、ほかのリポジトリでは試していない。
- 最後の確認（2026-12-29、Windows）: `agentflow` は 26 failed・719 passed・22 skipped、`agentflow-workflows` は 4 failed・382 passed（`auto_refactor` のフォルダを除く）。失敗の件数は、このプランの変更の前と同じ。`auto_refactor` のフォルダのテストは流していない。
- 計画との差分: 各ステップの「計画との差分」のとおり。
