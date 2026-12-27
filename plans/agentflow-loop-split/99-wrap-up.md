---
type: Plan Step
---

# 最後のステップ: 報告と削除の確認

手順は [plan-execution.md「完了後の後片付け」](../../../plans/guides/plan-execution.md#完了後の後片付け最後のステップ)。

## 報告事項

- [ ] `agentflow-run-control` のラフプランが「`agentflow-loop-split` の後にやる」と書いている。このプランを消すときに、待つ条件が済んだことに直す
- [ ] 実際のエージェントでの確認（一時リポジトリで `todo_runner --commit --verify` を 1 回。課金あり）は未実施。流すかはユーザーの返事待ち

## 完了記録

### Step 3

- `_iterate()` を内部クラス `_Loop` に置き換えた。1 回分の結果は `_Turn`（`after_run` の戻り値と検証の結果）、終わり方は `_End`（終了コードと stop_reason）。テストのファイルは変えていない。
- 認知的複雑度: `_iterate` 29 → 5、`execute` 14 → 4（`_execute`。呼び出しと記録の `_call_agent` は 6）、`run_loop` 12 → 11。ほかの関数は 10 以下。
- `run_loop` は目安の 10 を 1 超える。残るのは組み合わせの検査と例外ごとの記録で、上から順に読めるので、これ以上は分けない。
- テスト: 概要の 2 組（224 件・242 件）、コアだけの環境（238 件）、コア全体（507 件）、`auto_refactor` を含む `agentflow-workflows` 全体（469 件）がすべて成功。
