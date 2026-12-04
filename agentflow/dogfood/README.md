# wrapper/dogfood — ドッグフーディングの改善ネタと findings

`todo_runner` にこのリポジトリのコードを直させ、ワークフローの改善点を集めるサイクルの置き場。手順の正本はスキル [`wrapper-dogfood`](../../.claude/skills/wrapper-dogfood/SKILL.md)。ここには手順を書かない。

- [`backlog.md`](backlog.md) — 改善ネタの一覧（ドッグフーディングで直させるネタと、findings から出た wrapper 自身の改善）
- `findings/<run_id>.md` — 1 実行 1 ファイルの評価。`run_id` は `agentflow/logs/runs/<run_id>/`（gitignore）と `runs.py show <run_id>` で引ける。書式はスキルの `references/findings-template.md`

実行ログ本体（`logs/`）は Git に入れない。findings から `run_id` で指す。取り込んだ成果物のコミットは本文の `Dogfood-Run: <run_id>` で findings と結ぶ。
