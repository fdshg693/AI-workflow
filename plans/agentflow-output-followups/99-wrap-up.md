---
type: Plan Step
---

# 最後のステップ: 報告と削除の確認

手順は [plan-execution.md「完了後の後片付け」](../../../plans/guides/plan-execution.md#完了後の後片付け最後のステップ)。

## 報告事項

- [ ] ほかの端末の `config.toml` は、`minimal_agent` の `limits.claude.max_turns` を手で 5 にする必要がある（Step 1）
- [ ] agy のツールの入力と失敗は、実機で確認済み（1.6.4、macOS）。入力が遅れて届く場合の保留と、`DONE` で届く失敗は、単体テストだけ（Step 2）
- [ ] agy の見本の `minimal_agent` は `max_steps = 3`。1 ファイルを読んで答えるだけで 3 ステップを使うので、2 回に分けて読むと上限で止まる見込み（Step 2 の実機確認で気づいた。今回は直さない）
- [ ] agy も発話を溜めてから流すので、応答の途中でタイムアウトした回の本文は、画面と記録に残らない（Step 3 の調査で気づいた。今回は直さない）
- [ ] cursor・copilot・codex・cline のツールの結果は、実モデルで未確認（Step 5）

## 完了記録
