# 改善ネタ

上ほど先にやる。ネタの粒度と目標の書き方はスキルの `references/task-ideas.md`。済んだら findings へのリンクを付けて「済」に移す。

## ドッグフーディングで直させるネタ

- **automation の README とコードの食い違いを直す** — `automation/README.md` のオプション・設定キーの説明を読み比べ、食い違いがあれば `automation/automation/cli.py` と設定の読み込みに合わせる。`--verify-preset automation`
- **issue-to-pr のプロンプトの境界値テスト** — `issue-to-pr/issue_to_pr/prompts.py` に、空の本文・長い本文のテストを足す。`--verify-preset issue-to-pr`
- **runs.py の run_id が見つからないときの案内** — 前方一致で 0 件・複数件のときに、近い run_id の候補を出す（`wrapper/runs.py` と `test_runs.py`）。`--verify-preset wrapper`

## wrapper 自身の改善（findings から）

- **全完了を検出するのが次の反復の prepare** — 最後のタスクを終えた反復が上限の回だと `stop_reason=max_iterations`・exit 1 になる（スキル作成時の動作確認、`--max-iterations 1` で 1 タスクを完了した回）。`run_loop` で反復の後にも全完了を判定するか検討する
- **ワークフロー全体のコスト上限** — 1 呼び出しの `max_budget_usd` しか無い。`--max-total-cost-usd` で実行全体を止めたい
- **中断した実行の再開** — `--resume <run_id>` で同じ worktree・todo.json から続ける
- **振り返りの反復** — 実行の最後にエージェント自身に「やりにくかった点」を書かせる（自己申告なので findings の補助として扱う）
- **検証の失敗の扱い** — 今は記録とプロンプトへの注入だけ。止めるか・前進判定に使うかを findings を見て決める

## 済

（まだ無い）
