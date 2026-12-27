---
type: Plan Step
---

# 最後のステップ: 報告と削除の確認

手順は [plan-execution.md「完了後の後片付け」](../../../plans/guides/plan-execution.md#完了後の後片付け最後のステップ)。

## 報告事項

- [ ] ほかのコア（copilot_cli・agy・cline・copilot・cursor）への対応は、使う見込みのあるものから別のプランにするか決める（プラン作成時）
- [ ] 起動した端末の中で答える入力欄と、OS の通知が要るかは、使ってみてから決める（プラン作成時）
- [ ] ワークフローを SIGKILL すると、claude の CLI が残って作業を続ける（Step 1）。`--ask` が無くても起きるかを確かめ、直すかを決める
- [ ] 実行中の PC のスリープを防ぐかを決める（Step 1）。`command.py` の `keep_awake()`（`caffeinate`）は `--wait` のときだけ呼ばれる。`--ask` でも呼ぶなら条件を 1 つ足すだけで済む（Step 4）
- [ ] `todo_runner` は `--model` で選ばないモデルのコアの SDK も要求する。`--ask`・費用の上限の検査と同じ `usable_components()` に揃えるかを決める（Step 4）
- [ ] 質問の置き場はハードリンクを使うので、ログディレクトリが exFAT などにあると質問できない（Step 2）
- [ ] Windows でのロックと `meta.json` の置き換えは、macOS でしか試していないので未確認（Step 2）

## 完了記録
