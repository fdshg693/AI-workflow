---
type: Plan Step
---

# 最後のステップ: 報告と削除の確認

手順は [plan-execution.md「完了後の後片付け」](../../../plans/guides/plan-execution.md#完了後の後片付け最後のステップ)。

## 報告事項

- [x] ほかのコア（copilot_cli・agy・cline・copilot・cursor）への対応は、使う見込みのあるものから別のプランにするか決める（プラン作成時） → 改善ネタに追加: [backlog](../../agentflow-workflows/dogfood/backlog.md)
- [x] 起動した端末の中で答える入力欄と、OS の通知が要るかは、使ってみてから決める（プラン作成時） → 改善ネタに追加: [backlog](../../agentflow-workflows/dogfood/backlog.md)
- [x] ワークフローを SIGKILL すると、claude の CLI が残って作業を続ける（Step 1）。`--ask` が無くても起きるかを確かめ、直すかを決める → 改善ネタに追加: [backlog](../../agentflow-workflows/dogfood/backlog.md)
- [x] 実行中の PC のスリープを防ぐかを決める（Step 1）。`command.py` の `keep_awake()`（`caffeinate`）は `--wait` のときだけ呼ばれる。待たない実行でスリープを変えないのは意図した動きで、テストにも書いてある（Step 4） → 改善ネタに追加: [backlog](../../agentflow-workflows/dogfood/backlog.md)
- [x] `todo_runner` は `--model` で選ばないモデルのコアの SDK も要求する。`--ask`・費用の上限の検査と同じ `usable_components()` に揃えるかを決める（Step 4） → 改善ネタに追加: [backlog](../../agentflow-workflows/dogfood/backlog.md)
- [x] 質問の置き場はハードリンクを使うので、ログディレクトリが exFAT などにあると質問できない（Step 2） → 対応しない（使えない環境が限られる）。[ask.md](../../agentflow/src/agentflow/common/docs/ask.md) の「置き場」に記載済み
- [x] Windows でのロックと `meta.json` の置き換えは、macOS でしか試していないので未確認（Step 2） → 改善ネタに追加: [backlog](../../agentflow-workflows/dogfood/backlog.md)。ask.md の「限界」にも追記

## 完了記録

- **完了範囲**: `todo_runner`・`todo_detail_runner` の `--ask`、質問に答える `agentflow-workflows asks`（`wait`・`answer`・`list`・`reply`）、実行記録の表示、文書と `agentflow-cli` スキル。使えるコアは claude と codex。
- **検証結果**: 単体テストは全件通過（`agentflow-workflows` 542 件、`agentflow` 619 件。2026-12-28）。実 API の通しは 3 本（claude 2・codex 1）とも完了し、答えと時間切れの扱いが成果物に反映された（[Step 4](04-docs-and-trial.md#試行の結果2026-12-28)）。AskUserQuestion への受け渡し・`asks reply`・複数の質問は、実際の実行では試していない。
- **計画との差分**: [Step 2](02-ask-core.md#計画との差分)・[Step 3](03-cli.md#計画との差分) と [Step 4](04-docs-and-trial.md#計画との差分) に記載。要件の変更は無い。
