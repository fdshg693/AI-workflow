# agentflow/dogfood — ドッグフーディングの改善ネタと findings

`todo_runner` にこのリポジトリのコードを直させ、ワークフローの改善点を集めるサイクルの置き場。手順の正本はスキル [`agentflow-dogfood`](../../.claude/skills/agentflow-dogfood/SKILL.md)。ここには手順を書かない。

- [`backlog.md`](backlog.md) — 改善ネタの一覧（ドッグフーディングで直させるネタと、findings から出た agentflow 自身の改善）
- [`model-comparison.md`](model-comparison.md) — Claude（sonnet）と Codex（terra）に同じ種類の仕事をさせた比較。モデルを選ぶとき・測り直すときに読む
- `findings/<run_id>.md` — 1 実行 1 ファイルの評価。`run_id` は `agentflow/logs/runs/<run_id>/`（gitignore）と `agentflow runs show <run_id> --log-dir agentflow/logs` で引ける。書式はスキルの `references/findings-template.md`

実行ログ本体（`logs/`）は Git に入れない。findings から `run_id` で指す。取り込んだ成果物のコミットは本文の `Dogfood-Run: <run_id>` で findings と結ぶ。
