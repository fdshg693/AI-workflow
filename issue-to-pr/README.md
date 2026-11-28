# GitHub ISSUE の Docker worker

認可された GitHub ISSUE 1 件を処理する worker。`tool:claude-code` と任意の `model:<alias>` を使い、Claude Agent SDK を使い捨て Docker コンテナで実行する。ホストが変更差分を検証し、作業ブランチへの push、PR 作成と確認、ISSUE 返信を行う。

ISSUE の検知・ラベル付与者の認可・試行記録は [automation](../../automation/README.md) の ISSUE トリガーが行い、この worker を `python -m issue_agent.worker --issue-number <N>` として起動する。詳しい設計は [AGENTS.md](AGENTS.md) を参照する。

## セットアップ

### 前提条件（初回のみ）

1. `gh` CLI でログイン済みであること（`gh auth status` で確認）。ログインアカウントは対象リポジトリの collaborator である必要がある。
2. Docker を起動し、`docker build -t claude-docker:local workflow/claude-docker` を実行する。対象 checkout の `origin` の fetch・push URL はともに設定した GitHub リポジトリを指す必要がある。ホストの Git にそのブランチへ push できる資格情報とコミット用のユーザー名・メールを設定する。`ANTHROPIC_API_KEY` は環境変数、`issue-agent/.env`、`claude-docker/.env` の順で使用する。詳細は [Claude Docker](../../claude-docker/README.md) を参照。
3. `cp workflow/schedule/issue-agent/config.example.toml workflow/schedule/issue-agent/config.toml` で設定を作成し、対象リポジトリ・モデル・上限を編集する。
4. リポジトリルートで `uv sync` する（ルートの `pyproject.toml` の workspace member として本パッケージが含まれる）。
5. ISSUE の監視は automation の ISSUE トリガーで設定する。手順は [automation の README](../../automation/README.md#issue-トリガー) を参照する。既存の監視からの切り替えは[切替手順](#既存の監視を切り替える)に従う。

## 手動で 1 件実行する

worker は 1 件の ISSUE を処理して終了し、結果を JSON で標準出力に出す。成功なら終了コード 0。

```bash
uv run python -m issue_agent.worker --issue-number <issue_number>
```

`workflow/` を単体 clone した場合は、そのルートから `uv run --project schedule/issue-agent python -m issue_agent.worker --issue-number <issue_number>` を使う。通常はこの worker を automation の route から起動する。

## 設定とモデル

設定は [config.example.toml](config.example.toml) をコピーして作る `config.toml` にまとめる。`[github]` は対象リポジトリ、`[paths].worktree_root` は worktree の置き場。`model:opus` のようなラベルは `[models]` のエイリアスを選び、未指定なら `models.default` を使う。SDK にはそのエイリアスの `id` を渡す。未知のラベルや不正な設定は実行前に拒否する。

秘密情報は `.env` または環境変数に置く。`ISSUE_AGENT_*` は一時上書きとして使用でき、空文字は無視する。名前は [AGENTS.md](AGENTS.md#設定) を参照。エージェントのタイムアウトは worker のタイムアウトより短く設定する。worker の残り時間から Docker の回収時間を差し引いて実行上限を決める。実行ログにはモデル・セッション・ターン数・費用と終了理由が JSON で記録される。

## 既存の監視を切り替える

旧版の監視（`scripts/check.ps1` と `issue_agent.check`）は削除した。ISSUE の監視は automation の ISSUE トリガーで行う。切り替えるときは次を確認する。

1. 旧版の `jobs.yaml` の `issue-agent-check` を無効にして同期し、旧監視が起動しないことを確認する。
2. 旧版の `state.db` を automation の設定の `state_db_path` に指定すると、試行記録を引き継げる。ISSUE 番号がキーなので、対象リポジトリごとに DB を分ける。
3. automation の設定で `automation issue poll` を手動で 1 周期実行し、試行済みの ISSUE がスキップされることを確認してから、タイマーのジョブを有効にする。

## 試行記録と作業ツリー

### 誤って打ち切った ISSUE を再試行させたい場合

試行記録は automation の `attempts` コマンドで扱う。`--config` には ISSUE トリガーの設定 YAML を指定する。

```bash
uv run --locked automation issue attempts reset --config <yaml> <issue_number>
uv run --locked automation issue attempts show --config <yaml> <issue_number>
```

`show` は `log_file` を含む記録を表示する（読み取り専用）。ログは監視の `log_dir` に保存される（`issue-<issue_number>-<開始時刻>.log`、gitignore 対象）。

### worktree の後片付け

PR 確認に失敗すると調査用の worktree パスがログに残る。ホスト側でコミットまで進んだ場合、そのコミット ID も記録する。不要な worktree は対象リポジトリから削除できる。

```bash
git worktree remove --force <path>
```

PR を確認できた場合は、今回の worktree を自動で削除する。試行記録をリセットして再実行すると、既に確認できる対象 PR を再利用する。push 後に中断した場合は、保留 ref とリモートの同名ブランチの一致を確認してから PR 作成を再開する。
