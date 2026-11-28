# schedule/ — スケジュール実行

ローカルの定期実行に使う独立した uv パッケージの置き場。アンブレラでは `issue-agent` が workspace member として
`ai-schedule` と [claude-docker](../claude-docker/AGENTS.md) をパス依存で取り込む。

| フォルダ                                    | 内容                                                                                        |
| ------------------------------------------- | ------------------------------------------------------------------------------------------- |
| [ai-schedule](ai-schedule/README.md)        | 時刻ジョブの Windows タスク・macOS LaunchAgent への同期、単体実行、移行。共通ランナーを持つ |
| [issue-agent](issue-agent/README.md)        | 認可済み ISSUE 1 件を処理する Docker worker。監視は automation の ISSUE トリガーへ移した    |
| [claude-docker](../claude-docker/README.md) | Claude の Docker 実行とパッチ生成。手動 CLI と既定の ISSUE worker から利用する              |

## 関係

ISSUE の監視（検知・認可・試行記録）と時刻ジョブは `workflow/automation` が担当する。`issue-agent` は監視を持たず、認可済みの ISSUE 1 件を `--issue-number` で受け取って処理する。

既定 worker は Claude Docker に差分の作成を依頼し、検証・push・PR 作成と確認・ISSUE 返信をホストで行う。

## 約束

- 新しい定期実行のジョブは、`ai-schedule sync` で Windows のタスクスケジューラまたは macOS のログインユーザーの LaunchAgent に登録する。
- 設定・秘密はパッケージごとのフォルダに置く（`config.toml` / `.env` / `config/jobs.yaml` は gitignore 済み。Git には `*.example.*` だけ）
- 新しいフォルダを足したら `AGENTS.md`・`CLAUDE.md`（`@./AGENTS.md`）を置き、この表と [`../README.md`](../README.md) に追記する

## テスト

アンブレラのルートで `uv run --locked pytest --import-mode=importlib workflow/schedule/ai-schedule/tests workflow/schedule/issue-agent/tests workflow/claude-docker/tests`。
Windows タスクと macOS LaunchAgent の登録・発火、および GitHub 上での確認は、上の各 README の運用手順を参照する。
