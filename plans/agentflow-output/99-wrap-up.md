---
type: Plan Step
---

# 最後のステップ: 報告と削除の確認

手順は [plan-execution.md「完了後の後片付け」](../../../plans/guides/plan-execution.md#完了後の後片付け最後のステップ)。

## 報告事項

- [x] agy のツールの入力は未対応。`agy` のある端末で、`step_update` に入力が載るかを確かめる（Step 1） → 別のプラン: [agentflow-output-followups](../agentflow-output-followups/rough/01-remaining.md)
- [x] copilot は発話を断片ごとに流すので、`tools` の画面で `agent:` の行が細かく分かれる（Step 1） → 別のプラン: [agentflow-output-followups](../agentflow-output-followups/rough/01-remaining.md)
- [x] ツールの結果の取得は未対応。足し方は概要の「主要な決定事項」（概要） → 別のプラン: [agentflow-output-followups](../agentflow-output-followups/rough/01-remaining.md)
- [x] `minimal_agent` は設定の `limits.claude.max_turns` が 1 だと、ファイルを読ませる質問で答えの前に上限で止まる（手元の設定で確認。`config.example.toml` も 1）。上限を上げるかは未定（Step 2） → 別のプラン: [agentflow-output-followups](../agentflow-output-followups/rough/01-remaining.md)

## 完了記録

- **完了範囲**: `--show final|tools`（既定は `tools`）を 3 つのワークフローに足した。ツールの入力の要約（agy を除く）と最後の応答を、画面・`events.jsonl`・`runs show` で見られるようにした。`minimal_agent` の設定の行と失敗の知らせは標準エラーに移した。
- **検証結果**: agentflow 443 件、agentflow-workflows 218 件、`auto_refactor` 190 件、cline ブリッジ 21 件のテストが通った。実モデル（claude の haiku）の `minimal_agent` で、`final` の標準出力が答えだけになること、`tools` で読んだファイルが分かること、上限で止まった回の原因が標準エラーに出ることを確かめた。claude 以外のコアと反復ワークフローは、実モデルでは流していない。
- **計画との差分**: 各ステップの「計画との差分」。
