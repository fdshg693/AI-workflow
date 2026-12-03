# issue-to-pr

認可済みの GitHub ISSUE 1 件を処理するアクション。ISSUE 本文と `model:` ラベルを使い、Claude Agent SDK を使い捨ての Docker コンテナで実行する。ホストが変更差分を検証し、作業ブランチへ push して PR を作り、ISSUE に結果を返す。

ISSUE の検知・ラベル付与者の認可・試行記録は [automation](../automation/README.md) の ISSUE トリガーが行い、次のように起動する。

```bash
python -m issue_to_pr --repository <owner/repo> --issue-number <N>
```

詳しい設計と責務の分担は [AGENTS.md](AGENTS.md) を参照する。

## セットアップ

1. `gh` CLI でログイン済みであること（`gh auth status` で確認）。ログインアカウントは対象リポジトリの collaborator である必要がある。
2. Docker を起動し、`docker build -t claude-docker:local workflow/claude-docker` を実行する。対象 checkout の `origin` の fetch・push URL はともに対象の GitHub リポジトリを指す必要がある。ホストの Git にその作業ブランチへ push できる資格情報と、コミット用のユーザー名・メールを設定する。
3. `ANTHROPIC_API_KEY` を用意する。環境変数、`workflow/issue-to-pr/.env`、`workflow/claude-docker/.env` の順で探す。`.env` の見本は [.env.example](.env.example)。詳細は [Claude Docker](../claude-docker/README.md) を参照。
4. `cp config.example.toml config.toml` で設定を作り、モデルと上限を編集する。`config.toml` は gitignore 対象。
5. 依存を入れる。アンブレラの clone では `uv sync` を実行する。`workflow/` を単体で clone した場合は、`workflow/` で `uv sync --project issue-to-pr` を実行する。

## 手動で 1 件実行する

標準出力に結果を 1 行の JSON で出す。終了コードは 0（PR を確認）、1（処理に失敗）、2（引数または設定が不正）。

```bash
# アンブレラの clone（アンブレラのルートで実行する）
uv run --locked python -m issue_to_pr --repository <owner/repo> --issue-number <N>

# workflow/ を単体で clone した場合（workflow/ のルートで実行する）
uv run --project issue-to-pr python -m issue_to_pr --repository <owner/repo> --issue-number <N>
```

`--repository` は `owner/repo` の形式だけを受け付ける。`--issue-number` は正の整数だけを受け付ける。どちらも外部入力として検証する。

実際に ISSUE を処理する場合は、automation の ISSUE トリガーの route から起動する。route の見本は [github-issue.example.yaml](../automation/config/github-issue.example.yaml) の `tool:claude-code`。その route の `python` は、この環境の Python の絶対パスに置き換える。

## 設定

設定は `config.toml` にまとめる。対象リポジトリは含めず、起動引数で渡す。

| 節         | 内容                                                                                                                                                       |
| ---------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `[models]` | エイリアスと SDK に渡すモデル ID。`default` は `model:` ラベルが無いときのエイリアス                                                                       |
| `[limits]` | `max_turns`・`max_budget_usd`・`agent_timeout_seconds`・`total_timeout_seconds`                                                                            |
| `[paths]`  | `worktree_root`。相対パスは `workflow/issue-to-pr` 基準。既定値は `../../../ai-worktrees`（アンブレラの親の `ai-worktrees`、既定では `/…/C/ai-worktrees`） |

- `model:<エイリアス>` の ISSUE ラベルで、そのエイリアスを使う。無指定なら `models.default`。未知のエイリアスや複数の `model:` ラベルは、Docker を起動する前に失敗にする。
- `agent_timeout_seconds` は Docker の実行上限。`total_timeout_seconds` は ISSUE の取得から PR の確認までの全体の上限で、`agent_timeout_seconds` より長くする。Docker の回収時間を確保するため、実行上限は残り時間から差し引いた値と小さい方を使う。
- route の `timeout_seconds`（automation 側）は `total_timeout_seconds` より長くする。超えると automation が結果を記録せずに打ち切る。パッケージをまたぐため、この処理は値を検証できない。timer ジョブの `timeout_seconds` は route の値より長くする（[automation の README](../automation/README.md#issue-トリガー) を参照）。

環境変数で一時的に上書きできる。空文字は無視する。

| 環境変数                            | 上書きする項目                 |
| ----------------------------------- | ------------------------------ |
| `ISSUE_TO_PR_MAX_TURNS`             | `limits.max_turns`             |
| `ISSUE_TO_PR_AGENT_TIMEOUT_SECONDS` | `limits.agent_timeout_seconds` |
| `ISSUE_TO_PR_TOTAL_TIMEOUT_SECONDS` | `limits.total_timeout_seconds` |
| `ISSUE_TO_PR_MAX_BUDGET_USD`        | `limits.max_budget_usd`        |
| `ISSUE_TO_PR_WORKTREE_ROOT`         | `paths.worktree_root`          |

## GitHub に見える名前

作業ブランチは `issue-agent/issue-<N>`、保留 ref は `refs/issue-agent/…` のまま変えない。既存の PR と中断した試行の再開に使われるため、パッケージ名を変えても旧名を使う。

## worktree の後片付け

PR を確認できた実行は、使い捨ての worktree を自動で削除する。失敗した実行は調査用に worktree を残し、パスをログに出す。不要になった worktree は対象リポジトリから削除できる。

```bash
git worktree remove --force <path>
```

push 後に中断した場合は、保留 ref とリモートの作業ブランチが一致することを確認してから PR 作成を再開する。試行記録をリセットして再実行すると、既に確認できる対象 PR を再利用する。試行記録の扱いは [automation の README](../automation/README.md#issue-トリガー) を参照する。

## GitHub テスト用リポジトリで確認する

本番のリポジトリに触れる前に、テスト用の GitHub リポジトリで次を確認する。

1. テスト用リポジトリを clone し、`origin` の fetch・push URL を両方とも `https://github.com/<owner>/<repo>` にする。
2. テスト用の ISSUE を作り、`tool:claude-code` のラベルを付ける（認可された collaborator のアカウントで付ける）。
3. 上の手動実行の手順で、そのリポジトリの ISSUE 番号を指定して 1 件実行する。
4. 標準出力の JSON の `success` が `true` で、`pr_url` の PR が作られていることを確認する。ISSUE に結果のコメントが付くことも確認する。

Docker を使うため、Claude の費用が発生する。ISSUE 本文は外部入力なので、テスト用のリポジトリでだけ試す。
