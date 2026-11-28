# GitHub ISSUE の Docker worker

[README.md](README.md) に設定・起動・再試行・ログの確認方法を記載する。

## 役割

監視（ISSUE の検知・ラベル付与者の認可・試行記録）は [workflow/automation](../../automation/AGENTS.md) の ISSUE トリガーが行う。この worker は認可された ISSUE 1 件を、`--issue-number` で受け取って処理する。監視の設定（対象リポジトリ・ルート・試行記録の DB）は読まない。

## 既定 worker

- `dispatch.py` は `tool:claude-code` と任意の `model:<alias>` を解決し、[Claude Docker](../../claude-docker/AGENTS.md) の単体実行入口へプロンプト、モデル ID、実行上限を渡す。
- `worker.py` と `worktree.py` は、設定した GitHub リポジトリに fetch・push 両方の `origin` URL が一致する作業ツリーを選び、GitHub の既定ブランチをベースにする。使い捨ての detached worktree を準備し、差分を一時 Git インデックスへ適用する。通常ファイルの差分を検証してホストでコミットする。
- ホストの Git と `gh` が作業ブランチへの push、PR 作成、PR 確認、ISSUE 返信を行う。push は予約された作業ブランチの新規作成だけを許可する。中断時の再試行はローカルの保留 ref とリモートの作業ブランチを照合する。対象リポジトリ・head・base が一致する open PR を確認できた時点で成功とする。
- PR 確認後に worktree を削除する。失敗時はパスをログへ記録して保持する。コメント投稿や削除の失敗は作業結果と別にログへ記録する。
- ISSUE 本文は外部入力として `prompts.py` のテンプレートへ渡す。コンテナ側で利用できるツール・接続先は Claude Docker の設定が管理する。
- worker のタイムアウト（`limits.worker_timeout_seconds`）は、呼び出し側（automation の route の `timeout_seconds`）より短くする。

## 設定

設定は `config.toml`、秘密は `.env` またはプロセス環境に置く。`ISSUE_AGENT_*` の一時上書きでは空文字を未設定として扱う。

上書きできる名前は `ISSUE_AGENT_OWNER`、`ISSUE_AGENT_REPO`、`ISSUE_AGENT_MAX_TURNS`、`ISSUE_AGENT_AGENT_TIMEOUT_SECONDS`、`ISSUE_AGENT_WORKER_TIMEOUT_SECONDS`、`ISSUE_AGENT_MAX_BUDGET_USD`、`ISSUE_AGENT_WORKTREE_ROOT`。
