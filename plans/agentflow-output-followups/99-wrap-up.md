---
type: Plan Step
---

# 最後のステップ: 報告と削除の確認

手順は [plan-execution.md「完了後の後片付け」](../../../plans/guides/plan-execution.md#完了後の後片付け最後のステップ)。

## 報告事項

- [ ] ほかの端末の `config.toml` は、`minimal_agent` の `limits.claude.max_turns` を手で 5 にする必要がある（Step 1）
- [ ] agy のツールの入力と結果は、実機で未確認。`agy` のある端末で `minimal_agent` にファイルを 1 つ読ませ、読んだファイルが出るかを見る（Step 2・5）
- [ ] agy も発話を溜めてから流すので、応答の途中でタイムアウトした回の本文は、画面と記録に残らない（Step 3 の調査で気づいた。今回は直さない）
- [ ] cursor・copilot・codex・cline のツールの結果は、実モデルで未確認（Step 5）

## 完了記録
