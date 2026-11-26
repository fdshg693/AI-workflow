# GitHub ISSUE の監視と Docker worker

[README.md](README.md) に設定・起動・再試行・ログの確認方法を記載する。

## 監視

- `check.py` が 1 周期の ISSUE 検知、ラベル付与者の認可、SQLite の試行記録を担当する。最後の付与者を `allowed_logins` と照合する。空なら GitHub の collaborator 一覧を使う。対応外ラベルの通知にも認可と試行記録を適用する。
- 試行開始の原子的な記録に成功した周期だけが処理する。周期の件数上限は起動を試みた件数で数える。共通ランナーがコマンドを同期実行し、終了コード、ログ、タイムアウトを監視側で記録する。
- [設定例](config.example.toml) の `[execution]` を指定すると固定コマンドを起動する。省略すると `issue_agent.worker` を起動する。監視と固定コマンドの経路には Docker デーモンや Claude Agent SDK が不要。

## 既定 worker

- `dispatch.py` は `tool:claude-code` と任意の `model:<alias>` を解決し、[Claude Docker](../../claude-docker/AGENTS.md) の単体実行入口へプロンプト、モデル ID、実行上限を渡す。
- `worker.py` と `worktree.py` は、設定した GitHub リポジトリに fetch・push 両方の `origin` URL が一致する作業ツリーを選び、GitHub の既定ブランチをベースにする。使い捨ての detached worktree を準備し、差分を一時 Git インデックスへ適用する。通常ファイルの差分を検証してホストでコミットする。
- ホストの Git と `gh` が作業ブランチへの push、PR 作成、PR 確認、ISSUE 返信を行う。push は予約された作業ブランチの新規作成だけを許可する。中断時の再試行はローカルの保留 ref とリモートの作業ブランチを照合する。対象リポジトリ・head・base が一致する open PR を確認できた時点で成功とする。
- PR 確認後に worktree を削除する。失敗時はパスをログへ記録して保持する。コメント投稿や削除の失敗は作業結果と別にログへ記録する。
- ISSUE 本文は外部入力として `prompts.py` のテンプレートへ渡す。コンテナ側で利用できるツール・接続先は Claude Docker の設定が管理する。

## 設定

設定は `config.toml`、秘密は `.env` またはプロセス環境に置く。`ISSUE_AGENT_*` の一時上書きでは空文字を未設定として扱う。ラベルとログインの上書きはカンマ区切り。

上書きできる名前は `ISSUE_AGENT_OWNER`、`ISSUE_AGENT_REPO`、`ISSUE_AGENT_TOOL_LABELS`、`ISSUE_AGENT_SUPPORTED_TOOL_LABELS`、`ISSUE_AGENT_ALLOWED_LOGINS`、`ISSUE_AGENT_MAX_TURNS`、`ISSUE_AGENT_AGENT_TIMEOUT_SECONDS`、`ISSUE_AGENT_WORKER_TIMEOUT_SECONDS`、`ISSUE_AGENT_MAX_ISSUES_PER_CYCLE`、`ISSUE_AGENT_MAX_BUDGET_USD`、`ISSUE_AGENT_STATE_DB_PATH`、`ISSUE_AGENT_LOG_DIR`、`ISSUE_AGENT_WORKTREE_ROOT`。
