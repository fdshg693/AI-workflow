# GitHub ISSUE の監視と Docker worker

GitHub ISSUE に監視対象のラベルを付けると、`workflow/schedule/ai-schedule` から定期的に呼ばれるチェックスクリプトが付与者を認可し、設定したコマンドを実行する。既定の worker は `tool:claude-code` と任意の `model:<alias>` を使い、Claude Agent SDK を使い捨て Docker コンテナで実行する。ホストが変更差分を検証し、作業ブランチへの push、PR 作成と確認、ISSUE 返信を行う。

## セットアップと起動

### 前提条件（初回のみ）

1. `gh` CLIでログイン済みであること（`gh auth status`で確認）。ログインアカウントは対象リポジトリのcollaboratorである必要がある（ラベル付与者の認可判定の照合先が`gh api repos/{owner}/{repo}/collaborators`のため、`gh`自身のトークンの権限とは別に、認可対象ユーザー側の権限も要件になる）。
2. 既定 worker を使う場合は Docker を起動し、`docker build -t claude-docker:local workflow/claude-docker` を実行する。対象 checkout の `origin` の fetch・push URL はともに設定した GitHub リポジトリを指す必要がある。ホストの Git にそのブランチへ push できる資格情報とコミット用のユーザー名・メールを設定する。`ANTHROPIC_API_KEY` は環境変数、`issue-agent/.env`、`claude-docker/.env` の順で使用する。モデルの設定は既存の ISSUE 側 `config.toml` を使う。詳細は [Claude Docker](../../claude-docker/README.md) を参照。
3. `cp workflow/schedule/issue-agent/config.example.toml workflow/schedule/issue-agent/config.toml` で設定を作成し、対象リポジトリ・モデル・上限を編集する。
4. リポジトリルートで`uv sync`する（ルートの`pyproject.toml`のworkspace memberとして本パッケージが含まれる）。
5. [jobs.example.yaml](../ai-schedule/config/jobs.example.yaml) の `issue-agent-check` を `jobs.yaml` に追加し、パスを編集する。既存の監視は[切替手順](#既存の監視を切り替える)に従う。新規登録は手動で 1 周期を確認し、[ai-schedule の同期手順](../ai-schedule/README.md)で登録する。

### 起動方法

`workflow/schedule/ai-schedule`のintervalジョブが`scripts/check.ps1`経由で`uv run python -m issue_agent.check`を定期実行する。1回の実行で1周期分だけ処理して終了する（常駐プロセスではない）。動作確認のため手動で1周期分だけ実行したい場合:

```bash
uv run python -m issue_agent.check
```

`workflow/` を単体 clone した場合は、そのルートから `uv run --project schedule/issue-agent python -m issue_agent.check` を使う。

### 停止方法

`workflow/schedule/ai-schedule/config/jobs.yaml` の該当ジョブを `enabled: false` にして同期する。アンブレラのルートから `uv run --locked ai-schedule sync workflow/schedule/ai-schedule/config/jobs.yaml` を実行する。起動済みの周期があれば終了を待つ。再開後は同じ SQLite DB を使い、未試行の ISSUE から処理する。

### 設定とモデル

固定コマンドを実行する場合は、[config.example.toml](config.example.toml) の `[execution]` 例を使う。
`{ trigger = "repository" }` と `{ trigger = "issue_number" }` を必要な引数に置ける。
監視に必要な設定は `[github]`、`limits.max_issues_per_cycle`、`limits.worker_timeout_seconds`、
`paths.state_db_path`、`paths.log_dir`。コマンドは監視プロセスの作業ディレクトリを継承する。

設定は [config.example.toml](config.example.toml) をコピーして作る `config.toml` にまとめる。`model:opus` のようなラベルは `[models]` のエイリアスを選び、未指定なら `models.default` を使う。SDK にはそのエイリアスの `id` を渡す。未知のラベルや不正な設定は実行前に拒否する。

秘密情報は `.env` または環境変数に置く。`ISSUE_AGENT_*` は一時上書きとして使用でき、空文字は無視する。名前は [AGENTS.md](AGENTS.md#設定) を参照。エージェントのタイムアウトは worker のタイムアウトより短く設定する。worker の残り時間から Docker の回収時間を差し引いて実行上限を決める。実行ログにはモデル・セッション・ターン数・費用と終了理由が JSON で記録される。

## 既存の監視を切り替える

1. 旧版のリビジョン、`jobs.yaml`、`config.toml`、実行ユーザー、`.env` と環境変数によるパスの上書きを控える。既存のタスク名、対象リポジトリ、ラベルと認可設定を引き継ぐ。
2. 旧設定で監視ジョブを無効にして同期する。対象タスクの登録が消え、Windows 上で起動済みの `check.ps1`、監視プロセスと worker がすべて終了したことを確認する。手動起動した周期があれば、その終了も待つ。この時点で SQLite のバックアップと既存ログの控えを取得する。
3. 新版を用意して `uv sync --locked` を実行する。同じ SQLite DB とログディレクトリを使う。checkout を変える場合は、相対パスの解決先が変わるため、元のファイル・ディレクトリを指す絶対パスを指定する。試行のキーは ISSUE 番号なので、テスト用リポジトリには専用の DB とログディレクトリを使う。
4. 固定コマンドの経路なら `[execution].command` を設定する。Docker の経路なら `[execution]` を省略し、イメージをビルドする。タスクを未登録のまま YAML に同名の有効なジョブを書き、設定の読み込み、`sync --dry-run`、手動 1 周期の順で確認する。以下はアンブレラのルートで実行する例。最後の引数には既存のジョブ名を指定する。

   ```powershell
   $jobs = 'workflow/schedule/ai-schedule/config/jobs.yaml'
   uv run --locked python -c "from pathlib import Path; import sys; from ai_schedule.config import load_config; load_config(Path(sys.argv[1]))" $jobs
   uv run --locked python -c "from issue_agent.environment import load_environment; from issue_agent.config import MonitorConfig; load_environment(); MonitorConfig.from_env()"
   uv run --locked ai-schedule sync $jobs --dry-run
   uv run --locked ai-schedule run $jobs issue-agent-check
   ```

5. `attempt_store --show` とログで既存の試行を参照できること、試行済みの ISSUE がスキップされること、検証用 ISSUE の処理結果を確認する。Docker の経路では対象の PR と ISSUE 返信も確認する。手動周期が終了してから `uv run --locked ai-schedule sync $jobs` を実行し、同名タスクと周期の復帰を確認する。

### 旧版へ戻す

新設定で監視ジョブを無効にして同期し、起動済みの周期と worker の終了を確認する。旧版のコード・依存環境と旧設定を復元する。ホストで Claude を直接実行する経路へ戻す場合も、この旧版への切替を行う。

SQLite DB とログには切替後の試行も含めて最新の実体を使う。復旧時の DB とログのパスを確認し、切替前の控えで上書きしたり試行をリセットしたりせず、旧版で `sync --dry-run` と `sync` を実行する。同じタスク名で登録され、切替後に処理した ISSUE も旧版で試行済みとして扱われることを確認する。

### GitHub テスト用リポジトリで確認する

1. テスト用 checkout の `origin` と監視先をテスト用リポジトリに揃える。専用の DB とログを設定し、認可されたアカウントでテスト ISSUE に `tool:claude-code` を付ける。
2. `[execution]` の表示例で 1 周期を実行し、ログに正しいリポジトリ名と ISSUE 番号が記録されることを確認する。同じ設定で再度実行し、その ISSUE の試行が増えないことを確認する。
3. 固定コマンドの周期を終えてから `[execution]` を外す。既定ブランチのテスト用ファイルを 1 か所変更する別の ISSUE を作成し、認可済みラベルを付けて 1 周期を実行する。対象リポジトリ、head、base と差分が正しい open PR、PR を参照する ISSUE 返信、成功した試行記録とログを確認する。再度実行し、PR と返信が増えないことも確認する。

## 試行記録と作業ツリー

### 誤って打ち切ったISSUEを再試行させたい場合

```bash
uv run python -m issue_agent.attempt_store --reset <issue_number>
```

### 試行記録・ログの確認方法

```bash
uv run python -m issue_agent.attempt_store --show <issue_number>
```

`log_file` カラムに、コマンドの標準出力と標準エラーを保存したログファイルのパスが記録される（`data/logs/issue-<issue_number>-<開始時刻>.log`、gitignore 対象）。

### worktreeの後片付け

PR 確認に失敗すると調査用の worktree パスがログに残る。ホスト側でコミットまで進んだ場合、そのコミット ID も記録する。不要な worktree は対象リポジトリから削除できる。

```bash
git worktree remove --force <path>
```

PR を確認できた場合は、今回の worktree を自動で削除する。試行記録をリセットして再実行すると、既に確認できる対象 PR を再利用する。push 後に中断した場合は、保留 ref とリモートの同名ブランチの一致を確認してから PR 作成を再開する。
