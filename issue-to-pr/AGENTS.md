# issue-to-pr — ISSUE 1 件を PR にするアクション

[README.md](README.md) に設定・起動・確認方法を記載する。

## 役割

認可済みの GitHub ISSUE 1 件を、`issue-to-pr --repository <owner/repo> --issue-number <N> [--checkout <clone>]` で処理する。登録済みの route が使うので、`python -m issue_to_pr` も残す。どの ISSUE を処理するかは呼び出し側が決める。ISSUE の検知・ラベル付与者の認可・試行記録は [automation](../automation/AGENTS.md) の ISSUE トリガーが行う。

このパッケージは `automation` を import しないし、その設定ファイルも読まない。`tool:` などのラベルの意味は持たない。`model:` ラベルだけ解釈する。

## ファイルの分担

| ファイル         | 責務                                                                                      |
| ---------------- | ----------------------------------------------------------------------------------------- |
| `__main__.py`    | 引数（`--repository` の検証を含む）、`init`、設定の読み込み、終了コード、結果の JSON 出力 |
| `pipeline.py`    | 1 件の処理の流れ。ISSUE 取得 → Docker → コミット → push → PR 確認                         |
| `report.py`      | ISSUE への返信文の組み立てと投稿、実行後の worktree の後片付け                            |
| `agent.py`       | `model:` ラベルの解決と、claude-docker の単体実行入口の呼び出し                           |
| `prompts.py`     | ISSUE 本文を埋め込むプロンプト（ISSUE 本文は外部入力として扱う）                          |
| `github.py`      | `gh` の呼び出し（この処理に必要なものだけ）                                               |
| `git_target.py`  | 対象 checkout の特定、保留 ref、作業ブランチの push                                       |
| `worktree.py`    | detached worktree の作成、差分の検証とコミット、後片付け                                  |
| `config.py`      | `config.toml` の読み込み、`ISSUE_TO_PR_*` による一時上書き                                |
| `environment.py` | `.env` の読み込み（既存の環境変数を上書きしない）。場所は claude-docker の `Places`       |

## 入力

- 引数: `--repository owner/repo`（`owner/repo` の形式に限る）と `--issue-number N`（正の整数）。リポジトリは引数だけで決まり、設定ファイルには書かない。`--checkout` は対象の手元の clone（次の節）。
- 設定と `.env` の場所は [README](README.md#設定) の順。起動したフォルダと対象リポジトリの設定・`.env` は、候補に足さない。`.env` は全変数を環境に入れるので、コミットされた `GIT_SSH_COMMAND` などで任意のコマンドが動く。
- `.env` と環境変数: 秘密（`ANTHROPIC_API_KEY`）。環境変数が優先。
- `config.toml`: `[models]`（エイリアスと ID）、`[limits]`（上限）、`[paths]`（worktree の置き場。相対パスは設定ファイルのフォルダ基準で、`Config.from_env` が絶対パスにする）。見本は [config.example.toml](config.example.toml)。
- 環境変数による一時上書き: `ISSUE_TO_PR_MAX_TURNS`、`ISSUE_TO_PR_AGENT_TIMEOUT_SECONDS`、`ISSUE_TO_PR_TOTAL_TIMEOUT_SECONDS`、`ISSUE_TO_PR_MAX_BUDGET_USD`、`ISSUE_TO_PR_WORKTREE_ROOT`。空文字は未設定として扱う。

## 対象の clone の決め方

`git_target.find_checkout` が決める。`--checkout` があればそれだけを、無ければ起動したフォルダの Git ルート → `workflow/` → その親の順に見る。

- **origin の照合を外さない。** fetch と push の URL が両方とも `--repository` と一致したものだけを使う。`--checkout` でも省かず、合わなければほかを探さずに止まる。違うリポジトリへ push しないため。
- worktree の置き場が対象の内側に入らない検査は、どの決め方でも効かせる。
- 保留 ref は対象の clone の中だけにある。同じリポジトリには同じ clone を使い続ける。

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
- 2: 引数・設定・API キーが不正か、無い。GitHub は呼ばない。

失敗の `detail` は ISSUE に投稿される。自分で書くエラーには、手元のパスを入れない。

PR の本文は固定の文にし、`Closes #N`・自動で作ったこと・テストを実行していないこと・マージの前に人が確かめることを書く（`github.build_pr_body`）。エージェントの発話は外部入力の影響を受けるので載せない。

ISSUE のコメントの「作業ブランチ」の行は、そのブランチが GitHub にあると確かめられたとき（既存の PR が見つかった、`remote_head()` が値を返した、push が成功した）だけ出す。worktree の有無では決めない。

ISSUE へのコメント投稿と worktree の後片付けの失敗は、ログに残すだけで結果を変えない。

## テスト

`gh`・Docker・Claude を呼ばないテストだけを書く。subprocess と `claude_docker.runner.run` は mock する。Git の検証は一時ディレクトリの実リポジトリで行う。

アンブレラのルートで `uv run --locked pytest workflow/issue-to-pr/tests`。
