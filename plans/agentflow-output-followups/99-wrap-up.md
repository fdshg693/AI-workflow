---
type: Plan Step
---

# 最後のステップ: 報告と削除の確認

手順は [plan-execution.md「完了後の後片付け」](../../../plans/guides/plan-execution.md#完了後の後片付け最後のステップ)。

## 報告事項

- [ ] ほかの端末の `config.toml` は、`minimal_agent` の `limits.claude.max_turns` を手で 5 にする必要がある（Step 1）
- [ ] agy のツールの入力と失敗は、実機で確認済み（1.6.4、macOS）。入力が遅れて届く場合の保留と、`DONE` で届く失敗は、単体テストだけ（Step 2）
- [ ] agy の見本の `minimal_agent` の `max_steps` を 3 から 10 に上げた（ツール 1 回で 2 ステップ、答えで 1 ステップ）。ほかの端末の `config.toml` で agy を使うなら、手で直す必要がある
- [ ] agy も発話を溜めてから流すので、応答の途中でタイムアウトした回の本文は、画面と記録に残らない（Step 3 の調査で気づいた。今回は直さない）
- [ ] cursor・copilot・codex・cline のツールの結果は、実モデルで未確認（Step 5）

## 完了記録
