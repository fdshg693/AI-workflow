# schedule/ — スケジュール実行

ローカルの定期実行に使うものの置き場。それぞれ独立した uv パッケージ（アンブレラの workspace member）。

| フォルダ                             | 内容                                                                                       |
| ------------------------------------ | ------------------------------------------------------------------------------------------ |
| [ai-schedule](ai-schedule/AGENTS.md) | `config/jobs.yaml` の内容に Windows タスクスケジューラを同期する CLI（`ai-schedule sync`） |
| [issue-agent](issue-agent/AGENTS.md) | `ai-schedule` から定期実行され、git worktree 上でエージェントに ISSUE を処理させる         |

## 関係

`ai-schedule` が `issue-agent/scripts/check.ps1` を interval ジョブとして呼ぶ。`issue-agent` 自身はループせず、1 回の実行で 1 周期を処理する。

## 約束

- 新しい定期実行のジョブは、`ai-schedule` を通して登録する（タスクスケジューラを直接いじらない）
- 設定・秘密はパッケージごとのフォルダに置く（`config.toml` / `.env` / `config/jobs.yaml` は gitignore 済み。Git には `*.example.*` だけ）
- 新しいフォルダを足したら `AGENTS.md`・`CLAUDE.md`（`@./AGENTS.md`）を置き、この表と [`../README.md`](../README.md) に追記する

## テスト

アンブレラのルートで `uv run pytest workflow/schedule/<フォルダ>`。
