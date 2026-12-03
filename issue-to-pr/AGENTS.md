# issue-to-pr — ISSUE 1 件を PR にするアクション

[README.md](README.md) に設定・起動・確認方法を記載する。

## 役割

認可済みの GitHub ISSUE 1 件を、`python -m issue_to_pr --repository <owner/repo> --issue-number <N>` で処理する。どの ISSUE を処理するかは呼び出し側が決める。ISSUE の検知・ラベル付与者の認可・試行記録は [automation](../automation/AGENTS.md) の ISSUE トリガーが行う。

このパッケージは `automation` を import しないし、その設定ファイルも読まない。`tool:` などのラベルの意味は持たない。`model:` ラベルだけ解釈する。

## ファイルの分担

| ファイル         | 責務                                                                              |
| ---------------- | --------------------------------------------------------------------------------- |
| `__main__.py`    | 引数（`--repository` の検証を含む）、設定の読み込み、終了コード、結果の JSON 出力 |
| `pipeline.py`    | 1 件の処理の流れ。ISSUE 取得 → Docker → コミット → push → PR 確認                 |
| `report.py`      | ISSUE への返信文の組み立てと投稿、実行後の worktree の後片付け                    |
| `agent.py`       | `model:` ラベルの解決と、claude-docker の単体実行入口の呼び出し                   |
| `prompts.py`     | ISSUE 本文を埋め込むプロンプト（ISSUE 本文は外部入力として扱う）                  |
| `github.py`      | `gh` の呼び出し（この処理に必要なものだけ）                                       |
| `git_target.py`  | 対象 checkout の特定、保留 ref、作業ブランチの push                               |
| `worktree.py`    | detached worktree の作成、差分の検証とコミット、後片付け                          |
| `config.py`      | `config.toml` の読み込み、`ISSUE_TO_PR_*` による一時上書き                        |
| `environment.py` | `.env` の読み込み（固定パス、既存の環境変数を上書きしない）                       |

## 入力

- 引数: `--repository owner/repo`（`owner/repo` の形式に限る）と `--issue-number N`（正の整数）。リポジトリは引数だけで決まり、設定ファイルには書かない。
- `.env` と環境変数: 秘密（`ANTHROPIC_API_KEY`）。環境変数が優先。
- `config.toml`: `[models]`（エイリアスと ID）、`[limits]`（上限）、`[paths]`（worktree の置き場）。見本は [config.example.toml](config.example.toml)。
- 環境変数による一時上書き: `ISSUE_TO_PR_MAX_TURNS`、`ISSUE_TO_PR_AGENT_TIMEOUT_SECONDS`、`ISSUE_TO_PR_TOTAL_TIMEOUT_SECONDS`、`ISSUE_TO_PR_MAX_BUDGET_USD`、`ISSUE_TO_PR_WORKTREE_ROOT`。空文字は未設定として扱う。

## GitHub に見える識別子は変えない

次の名前は GitHub 上の既存の PR と、中断した試行の再開に使われる。パッケージ名を変えても旧名のまま保つ。コードにも同じ理由のコメントを残す。

- 作業ブランチ `issue-agent/issue-<N>`（`git_target.branch_name`）
- 保留 ref `refs/issue-agent/<owner>/<repo>/…` と fetch 用の一時 ref `refs/issue-agent/fetch/…`（`git_target.py`）

試行記録（SQLite）は automation が持ち、ISSUE 番号をキーにする。この名前も変えない。

## タイムアウトの関係

次の順に長くする。

1. automation の route の `timeout_seconds` > `limits.total_timeout_seconds` > `limits.agent_timeout_seconds`。
2. `total_timeout_seconds` は ISSUE の取得から PR の確認までの全体。`agent_timeout_seconds` は Docker の実行上限で、残り時間から `CLEANUP_MARGIN` を引いた値と小さい方を使う。

起動時に検証するのは 2 だけ（`Limits`）。1 はパッケージをまたぐため、このパッケージでは検証できない。超えると automation 側が結果を記録せずに打ち切る。

## claude-docker との境界

- このパッケージは `claude_docker.runner.run` に、プロンプト・モデルのエイリアスと ID・上限・期限を渡し、結果の差分（patch）とセッション情報を受け取る。Docker・コンテナ・認証の扱いは claude-docker が持つ。
- ホストは差分を信用しない。通常ファイルの変更だけを一時インデックスに適用して検証し、そのあとにコミットする。シンボリックリンク・サブモジュール・`.gitmodules` の変更は拒否する。
- push は予約された作業ブランチの新規作成だけを許可する（`--force-with-lease=<ref>:`）。PR の作成と確認、ISSUE への返信はホストの `gh` が行う。
- 成功は、対象リポジトリ・head・base が一致する open PR を確認できた時点とする。

## 結果と終了コード

標準出力に 1 行の JSON を出す（`issue_number`・`success`・`session_id`・`commit_count`・`pr_url`・`detail`）。

- 0: PR を確認できた。
- 1: 処理に失敗した（Docker・Git・GitHub のいずれか）。失敗時の worktree は調査用に残す。
- 2: 引数または設定が不正。GitHub は呼ばない。

ISSUE へのコメント投稿と worktree の後片付けの失敗は、ログに残すだけで結果を変えない。

## テスト

`gh`・Docker・Claude を呼ばないテストだけを書く。subprocess と `claude_docker.runner.run` は mock する。Git の検証は一時ディレクトリの実リポジトリで行う。

アンブレラのルートで `uv run --locked pytest workflow/issue-to-pr/tests`。
