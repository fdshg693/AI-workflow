---
type: Plan Step
---

# 最後のステップ: 報告と削除の確認

手順は [plan-execution.md「完了後の後片付け」](../../../plans/guides/plan-execution.md#完了後の後片付け最後のステップ)。

## 報告事項

- [x] `agentflow-run-control` のラフプランの待つ条件を済んだことに直し、ループに組み込む場所を書き写した → `plans/agentflow-run-control/`
- [x] 実際のエージェントで `**/*` の Glob がフックに拒否された — 原因は claude コアの `protected_hit()` が場所を見ずに名前だけで判定すること → `agentflow-workflows/dogfood/backlog.md`

## 完了記録

### 全体

- 要件はすべて満たした。反復に選択肢を足すときに直すのは `command.py`・`LoopOptions`・使う処理の 3 か所になり、ループの本体は `_Loop` に分かれた。
- Step 1 で終わり方ごとのテストを足し（`4b238d0`）、Step 2 で引数をまとめ（`34a9afc`）、Step 3 で本体を分けた（`b852070`）。

### Step 3

- `_iterate()` を内部クラス `_Loop` に置き換えた。1 回分の結果は `_Turn`（`after_run` の戻り値と検証の結果）、終わり方は `_End`（終了コードと stop_reason）。テストのファイルは変えていない。
- 認知的複雑度: `_iterate` 29 → 5、`execute` 14 → 4（`_execute`。呼び出しと記録の `_call_agent` は 6）、`run_loop` 12 → 11。ほかの関数は 10 以下。
- `run_loop` は目安の 10 を 1 超える。残るのは組み合わせの検査と例外ごとの記録で、上から順に読めるので、これ以上は分けない。
- テスト: 概要の 2 組（224 件・242 件）、コアだけの環境（238 件）、コア全体（507 件）、`auto_refactor` を含む `agentflow-workflows` 全体（469 件）がすべて成功。
- 実際のエージェント（sonnet、`todo_runner --commit --verify --require-verify`、一時リポジトリ、2 タスク）: 2 反復・29 秒・$0.07 で `all_done`・終了コード 0。1 回目の検証の失敗が 2 回目のプロンプトの末尾に入り、2 回目で検証が通った。反復ごとのコミットとトレーラ、`runs show` の表示も正しい。停滞・上限・修正反復・コミットの失敗は、実際のエージェントでは通していない（単体テストだけ）。
