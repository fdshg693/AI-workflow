# 改善ネタ

上ほど先にやる。ネタの粒度と目標の書き方はスキルの `references/task-ideas.md`。済んだら findings へのリンクを付けて「済」に移す。

## ドッグフーディングで直させるネタ

- **issue-to-pr のプロンプトの境界値テスト** — `issue-to-pr/issue_to_pr/prompts.py` に、空の本文・長い本文のテストを足す。`--verify-preset issue-to-pr`
- **コミットの件名を短くする** — `wrapper/common/git_step.py` の件名を「先頭のタスク名 ＋ ほか N 件」にして 72 字程度で切り、全タスク名は本文に書く（`test_git_step.py` にテスト）。`--verify-preset wrapper`

## wrapper 自身の改善（findings から）

- **ワークフロー全体のコスト上限** — 1 呼び出しの `max_budget_usd` しか無い。`--max-total-cost-usd` で実行全体を止めたい
- **中断した実行の再開** — `--resume <run_id>` で同じ worktree・todo.json から続ける
- **振り返りの反復** — 実行の最後にエージェント自身に「やりにくかった点」を書かせる（自己申告なので findings の補助として扱う）
- **検証の失敗の扱い** — 今は記録とプロンプトへの注入だけ。止めるか・前進判定に使うかを findings を見て決める。1 回目の 2 実行では検証の失敗が 1 度も起きず、判断材料が無い（保留のまま）

## 済

- automation の README とコードの食い違いを直す — 食い違いは無かった（[af0b](findings/20261202T142934Z-todo_runner-af0b.md)）
- runs.py の run_id が見つからないときの案内 — 0 件のとき新しい順に 5 件の候補を出す（複数件はもともと出していた）。整えて取り込み（[0acd](findings/20261202T143146Z-todo_runner-0acd.md)）
- `--verify` をプロンプトで伝える — 検証コマンドの一覧と「確認だけのタスクは作らない」をシステムプロンプトの末尾に足した（todo_runner / todo_detail_runner、`common/verify.py` の `verify_guidance`）。コミット「feat(wrapper): tell the agent in the system prompt that --verify runs checks」。効果は 2 周目の findings で見る（[0acd](findings/20261202T143146Z-todo_runner-0acd.md)）
- prepare で止まった理由の記録 — `prepare` が止めた回に `stop.json` を書き、`runs.py show` の表に `stop: all_done` と出す（`--iteration` の文・`--json` にも）。コミット「feat(wrapper): judge completion after each iteration and record why prepare stopped」（[af0b](findings/20261202T142934Z-todo_runner-af0b.md)）
- 全完了を検出するのが次の反復の prepare — `run_loop` に `finished` を足し、成功した反復のコミットの後・停滞判定の前に全完了を判定する。上限の回の全完了も `all_done`・exit 0。同じコミット
- 1 反復で done になったタスク数の検査 — 記録の形式は増やさず、`runs.py show` が `before/`・`after/` の `todo.json` から数えて DONE 列に出し、2 以上なら表の下に警告（`--json` は `newly_done`）。過去の実行にも効く。止めるかは数が溜まってから。コミット「feat(wrapper): show newly done tasks, the last NEXT.md and a verify summary in runs.py show」（[af0b](findings/20261202T142934Z-todo_runner-af0b.md)・[0acd](findings/20261202T143146Z-todo_runner-0acd.md)）
- 最終の NEXT.md と検証の要約行を `runs.py show` に出す — 末尾に「最後の NEXT.md」（`after/` を持つ最後の反復、先頭 20 行）、VERIFY 列に `verify.json` の `tail` の最終行（`pass (185 passed, 1 skipped in 8.75s)`）。同じコミット（[af0b](findings/20261202T142934Z-todo_runner-af0b.md)・[0acd](findings/20261202T143146Z-todo_runner-0acd.md)）
