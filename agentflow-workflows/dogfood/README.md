# agentflow-workflows/dogfood — ドッグフーディングの改善ネタと findings

`todo_runner` にこのリポジトリのコードを直させ、ワークフローの改善点を集めるサイクルの置き場。手順の正本はスキル [`agentflow-dogfood`](../../.claude/skills/agentflow-dogfood/SKILL.md)。ここには手順を書かない。

`scripts/dogfood.py` が使い捨ての worktree（ブランチ `dogfood/<slug>`）を作り、その worktree のコードの `todo_runner` を `--commit --verify` 付きで起動する。設定・`.env` はメインのチェックアウトの `agentflow-workflows/config.toml`・`.env`、ログは `--log-dir agentflow-workflows/logs`。

- [`backlog.md`](backlog.md) — 改善ネタの一覧（ドッグフーディングで直させるネタと、findings から出た agentflow 自身の改善）
- [`model-comparison.md`](model-comparison.md) — モデルの実測の比較 2 件（Claude の sonnet と Codex の terra、ファイル分割での 5 コア・9 設定）。モデルを選ぶとき・測り直すときに読む
- `findings/<run_id>.md` — 1 実行 1 ファイルの評価。`run_id` は `agentflow-workflows/logs/runs/<run_id>/`（gitignore）と `agentflow-workflows runs show <run_id> --log-dir agentflow-workflows/logs` で引ける。書式はスキルの `references/findings-template.md`

実行ログ本体（`logs/`）は Git に入れない。findings から `run_id` で指す。取り込んだ成果物のコミットは本文の `Dogfood-Run: <run_id>` で findings と結ぶ。
