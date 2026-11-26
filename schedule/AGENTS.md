# schedule/ — スケジュール実行

ローカルの定期実行に使う独立した uv パッケージの置き場。アンブレラでは `issue-agent` が workspace member として
`ai-schedule` と [claude-docker](../claude-docker/AGENTS.md) をパス依存で取り込む。

| フォルダ                                    | 内容                                                                                        |
| ------------------------------------------- | ------------------------------------------------------------------------------------------- |
| [ai-schedule](ai-schedule/README.md)        | 時刻ジョブの Windows タスク・macOS LaunchAgent への同期、単体実行、移行。共通ランナーを持つ |
| [issue-agent](issue-agent/README.md)        | ISSUE の検知・認可・試行履歴、コマンドまたは既定 worker の実行、切替と復旧                  |
| [claude-docker](../claude-docker/README.md) | Claude の Docker 実行とパッチ生成。手動 CLI と既定の ISSUE worker から利用する              |

## 関係

`ai-schedule` が `issue-agent/scripts/check.ps1` を interval ジョブとして呼ぶ。`issue-agent` 自身はループせず、1 回の実行で 1 周期を処理する。

新形式の時刻ジョブは `ai-schedule run` が起動時に設定とトリガー値を解決する。共通ランナーは受け取った引数列を実行し、終了状態と出力を返す。

ISSUE は `issue-agent` がラベル付与者の認可と SQLite の試行記録を管理する。認可済みの ISSUE は
`config.toml` で選んだコマンドに渡し、リポジトリ識別子と ISSUE 番号を個別の引数として参照できる。
共通ランナーの終了状態と出力は `issue-agent` が試行結果とログに保存する。既定 worker が Claude Docker に差分の作成を依頼し、検証・push・PR 作成と確認・ISSUE 返信をホストで行う。

## 約束

- 新しい定期実行のジョブは、`ai-schedule sync` で Windows のタスクスケジューラまたは macOS のログインユーザーの LaunchAgent に登録する。
- 設定・秘密はパッケージごとのフォルダに置く（`config.toml` / `.env` / `config/jobs.yaml` は gitignore 済み。Git には `*.example.*` だけ）
- 新しいフォルダを足したら `AGENTS.md`・`CLAUDE.md`（`@./AGENTS.md`）を置き、この表と [`../README.md`](../README.md) に追記する

## テスト

アンブレラのルートで `uv run --locked pytest --import-mode=importlib workflow/schedule/ai-schedule/tests workflow/schedule/issue-agent/tests workflow/claude-docker/tests`。
Windows タスクと macOS LaunchAgent の登録・発火、および GitHub 上での確認は、上の各 README の運用手順を参照する。
