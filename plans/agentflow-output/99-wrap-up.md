---
type: Plan Step
---

# 最後のステップ: 報告と削除の確認

手順は [plan-execution.md「完了後の後片付け」](../../../plans/guides/plan-execution.md#完了後の後片付け最後のステップ)。

## 報告事項

- [ ] agy のツールの入力は未対応。`agy` のある端末で、`step_update` に入力が載るかを確かめる（Step 1）
- [ ] copilot は発話を断片ごとに流すので、`tools` の画面で `agent:` の行が細かく分かれる（Step 1）
- [ ] ツールの結果の取得は未対応。足し方は概要の「主要な決定事項」（概要）
- [ ] `minimal_agent` は設定の `limits.claude.max_turns` が 1 だと、ファイルを読ませる質問で答えの前に上限で止まる（手元の設定で確認。`config.example.toml` も 1）。上限を上げるかは未定（Step 2）

## 完了記録
