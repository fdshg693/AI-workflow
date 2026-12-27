---
type: Plan Step
---

# 最後のステップ: 報告と削除の確認

手順は [plan-execution.md「完了後の後片付け」](../../../plans/guides/plan-execution.md#完了後の後片付け最後のステップ)。

## 報告事項

- [ ] ほかのコア（copilot_cli・agy・cline・copilot・cursor）への対応は、使う見込みのあるものから別のプランにするか決める（プラン作成時）
- [ ] 起動した端末の中で答える入力欄と、OS の通知が要るかは、使ってみてから決める（プラン作成時）
- [ ] ワークフローを SIGKILL すると、claude の CLI が残って作業を続ける（Step 1）。`--ask` が無くても起きるかを確かめ、直すかを決める
- [ ] 実行中の PC のスリープを防ぐ（macOS の `caffeinate` など）かを決める（Step 1）
- [ ] 質問の置き場はハードリンクを使うので、ログディレクトリが exFAT などにあると質問できない（Step 2）
- [ ] Windows でのロックと `meta.json` の置き換えは、macOS でしか試していないので未確認（Step 2）

## 完了記録
