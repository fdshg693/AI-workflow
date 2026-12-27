---
type: Plan Step
---

# 最後のステップ: 報告と削除の確認

手順は [plan-execution.md「完了後の後片付け」](../../../plans/guides/plan-execution.md#完了後の後片付け最後のステップ)。

## 報告事項

- [x] ほかの端末の `config.toml` は、`minimal_agent` の `limits.claude.max_turns` を手で 5 にする必要がある（Step 1） → ユーザーに報告。値と理由は `config.example.toml` にある
- [x] agy の見本の `minimal_agent` の `max_steps` を 3 から 10 に上げた（ツール 1 回で 2 ステップ、答えで 1 ステップ）。ほかの端末の `config.toml` で agy を使うなら、手で直す必要がある → 同上
- [x] agy のツールの入力と失敗は、実機で確認済み（1.6.4、macOS）。入力が遅れて届く場合の保留と、`DONE` で届く失敗は、単体テストだけ（Step 2） → `cores/agy/AGENTS.md` に記載済み
- [x] agy も発話を溜めてから流すので、応答の途中でタイムアウトした回の本文は、画面と記録に残らない（Step 3 の調査で気づいた。今回は直さない） → `cores/agy/AGENTS.md` と `agentflow-workflows/dogfood/backlog.md`
- [x] cursor・copilot・codex・cline のツールの結果は、実モデルで未確認（Step 5） → 同じ `backlog.md`。各コアを次に使う回で見る

## 完了記録

- **完了範囲**: ラフプランの 4 件すべて。`minimal_agent` の上限、agy のツールの入力、copilot の発話のまとめ、全コアのツールの結果（`tool_result` の記録と `--show results`）。
- **検証結果**: agentflow・agentflow-workflows（`auto_refactor` を除く）・cline のブリッジのテストが通った。実機では claude と agy の画面を確認し、copilot_cli は実機の標準出力をコアに読ませて確認した。
- **計画との差分**: 結果を文字列にする部品を `common/tool_output.py` に共有した。agy の実機の確認は 1 回の予定が 3 回になった（[Step 5](05-tool-result-cores.md) の「実行中に判明した変更」）。
