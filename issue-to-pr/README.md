# issue-to-pr

認可済みの GitHub ISSUE 1 件を処理するアクション。ISSUE 本文と `model:` ラベルを使い、Claude Agent SDK を使い捨ての Docker コンテナで実行する。ホストが変更差分を検証し、作業ブランチへ push して PR を作り、ISSUE に結果を返す。

ISSUE の検知・ラベル付与者の認可・試行記録は [automation](../automation/README.md) の ISSUE トリガーが行い、次のように起動する。

```bash
issue-to-pr --repository <owner/repo> --issue-number <N> --checkout <対象の clone>
```

詳しい設計と責務の分担は [AGENTS.md](AGENTS.md) を参照する。

## 別のリポジトリで使う

対象は、手元に clone した GitHub のリポジトリならどれでもよい。導入から 1 件目の PR まで、上から順に進める。手順 7 だけが課金される。Claude Code から使うためのスキルは `skill-tools skills install issue-to-pr-cli` で入る。

1. **`gh` と Docker を用意する。** `gh auth status` でログインを確かめる。ログインアカウントは、対象リポジトリに書き込める collaborator である必要がある。Docker は Linux コンテナが動く状態で起動しておく。
2. **コマンドを入れる。** どのフォルダで実行してもよい。`claude-docker` のコマンドは `issue-to-pr` だけを入れても使えないので、2 つとも入れる。

   ```bash
   skill-tools tools install claude-docker
   skill-tools tools install issue-to-pr
   ```

   `skill-tools` が無ければ、AI の clone（`workflow/` を含むアンブレラ）のルートで `uv tool install --editable workflow/claude-docker` と `uv tool install --editable workflow/issue-to-pr` を実行しても同じ。コードは clone のものをそのまま使うので、clone は消さない。

3. **イメージを作る。** `claude-docker build`（課金なし。初回は数分）。既にイメージがあっても、AI の clone を更新したらやり直す。
4. **設定を作る。** `issue-to-pr init` で `~/.config/issue-to-pr/config.toml` を見本から作り、モデルと上限を編集する。1 件の費用の上限は `max_budget_usd`（見本は $5）。`claude-docker` の `config.toml` は要らない。
5. **API キーを書く。** `ANTHROPIC_API_KEY` を、環境変数か `~/.config/issue-to-pr/.env` に書く（ほかに読む場所は[設定](#設定)）。`.env` の見本は [.env.example](.env.example)。
6. **対象リポジトリを clone する。** `origin` の fetch・push URL はともに対象の GitHub リポジトリを指す必要がある。ホストの Git に、push できる資格情報と、コミット用のユーザー名・メールを設定する。
7. **1 件処理する。** 小さな ISSUE を 1 つ選び、本文を読んでから起動する。

   ```bash
   issue-to-pr --repository <owner/repo> --issue-number <N> --checkout <対象の clone>
   ```

   JSON の `success` が `true` なら、`pr_url` の PR と、ISSUE の結果のコメントを確かめる。初めて使うときは、[テスト用リポジトリ](#github-テスト用リポジトリで確認する)で試す。

手動の実行は、誰が書いた ISSUE かを確かめない。ISSUE の本文はそのまま Claude への指示になるので、公開リポジトリでは特に、起動の前に本文を読む。コンテナの中ではテストを実行できないので、PR はマージの前に人が確かめる。

### ラベルから起動する

手動で PR まで進んだら、ラベルを付けた ISSUE を [automation](../automation/README.md#issue-トリガー) から起動できる。ラベルを付けた人が許可されているかを確かめ、1 つの ISSUE につき 1 回だけ起動する。

1. `skill-tools tools install automation` で入れ、`automation init --issue` で `~/.config/automation/github-issue.yaml` を見本から作る。
2. `repository` を対象にし、`tool:claude-code` の route の `issue-to-pr` と `--checkout` を絶対パスにする。`issue-to-pr` の場所は `uv tool dir --bin` で分かる（Windows では `issue-to-pr.exe`）。使わない `tool:echo` の route は消す。許可する人を絞るなら `allowed_logins` に書く。
3. 対象リポジトリにラベルを作る: `gh label create tool:claude-code --repo <owner/repo>`
4. ISSUE にラベルを付け、`automation issue poll --dry-run --config <github-issue.yaml>` で下見する。起動する ISSUE と飛ばす ISSUE が理由つきで出る（コマンドは起動せず、課金も試行の記録も無い）。下見は route の `issue-to-pr` と `--checkout` のパスを確かめないので、手順 2 の値は自分で見直す。意図どおりなら `automation issue poll --config <github-issue.yaml>` を 1 回実行する。結果は `automation issue attempts show --config <github-issue.yaml> <N>` で見る（番号が分からなければ `attempts list`）。`poll` の終了コードは、起動した処理が失敗しても 0。
5. 定期実行するなら、`automation init` で `timer.yaml` を作り（既にあればそれを使う）、`automation issue poll` をジョブにする。書き方と登録は [automation の README](../automation/README.md#別のリポジトリで使う)。macOS と Linux では、`gh`・`docker` の場所を `extra_path` に書く。

確かめるのはラベルを付けた人だけで、本文を書いた人や、ラベルのあとの本文の変更は見ない。

## 手動で 1 件実行する

標準出力に結果を 1 行の JSON で出す。終了コードは 0（PR を確認）、1（処理に失敗）、2（引数または設定が不正）。

`--repository` は `owner/repo` の形式だけを受け付ける。`--issue-number` は正の整数だけを受け付ける。どちらも外部入力として検証する。

### 入れずに使う

アンブレラのルートで `uv sync`、`workflow/` の単体の clone では `uv sync --project issue-to-pr` を実行する。設定は AI の clone の中（`workflow/issue-to-pr/` の `config.toml` と `.env`。どちらも gitignore 済み）に置いてもよい。

```bash
# アンブレラのルートで
uv run --locked issue-to-pr --repository <owner/repo> --issue-number <N>

# workflow/ を単体で clone した場合（workflow/ のルートで実行する）
uv run --project issue-to-pr issue-to-pr --repository <owner/repo> --issue-number <N>
```

`python -m issue_to_pr` でも同じように動く。

### 対象の clone

`--checkout` に、対象リポジトリの手元の clone を渡す。worktree の作成・fetch・push はその clone で行い、作業中のファイルとブランチは変えない。

- 省略すると、起動したフォルダの Git ルート、`workflow/`、その親の順に、`origin` が `--repository` と一致するものを使う。
- 指定しても `origin` の照合は必ず行う。合わなければ止まり、ほかの候補は探さない。
- **同じリポジトリには、同じ clone を使い続ける。** 中断した試行の記録（保留 ref）はその clone の中だけにあり、別の clone では push 後の中断から再開できない。

## 設定

設定は `config.toml` にまとめる。対象リポジトリは含めず、起動引数で渡す。最初に見つかった 1 つを使い、その場所を標準エラーに出す。

- 設定: `--config` → `ISSUE_TO_PR_CONFIG` → `~/.config/issue-to-pr/config.toml` → AI の clone の `workflow/issue-to-pr/config.toml`。`--config` と環境変数で指定したものは、無ければ止まり、ほかを探さない
- `.env`: `~/.config/issue-to-pr/.env` → AI の clone の `workflow/issue-to-pr/.env` の順に両方読む。環境変数と、先に読んだ値を優先する
- `ANTHROPIC_API_KEY`: 上の 2 つに無ければ、[claude-docker の `.env`](../claude-docker/README.md#設定の場所) も探す
- `XDG_CONFIG_HOME`（絶対パス）があれば、`~/.config` の代わりに使う。`init` は、既に設定があれば上書きせずに止まる
- 対象リポジトリや起動したフォルダの設定と `.env` は読まない。コミットされた `.env` で任意のコマンドが動くのを防ぐため

| 節         | 内容                                                                                                                                      |
| ---------- | ----------------------------------------------------------------------------------------------------------------------------------------- |
| `[models]` | エイリアスと SDK に渡すモデル ID。`default` は `model:` ラベルが無いときのエイリアス                                                      |
| `[limits]` | `max_turns`・`max_budget_usd`・`agent_timeout_seconds`・`total_timeout_seconds`                                                           |
| `[paths]`  | `worktree_root`。`~` を使える。相対パスは、使った設定ファイルのフォルダが基準。見本は `~/ai-worktrees`。対象の clone の内側は指定できない |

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

PR を確認できた実行は、使い捨ての worktree を自動で削除する。失敗した実行は worktree を残し、パスをログに出す。ファイルは展開していないので中は空で、Claude の変更は残らない。原因は標準エラーと結果の `detail` で調べる。不要になった worktree は対象リポジトリから削除できる。

```bash
git worktree remove --force <path>
```

push 後に中断した場合は、保留 ref とリモートの作業ブランチが一致することを確認してから PR 作成を再開する。試行記録をリセットして再実行すると、既に確認できる対象 PR を再利用する。試行記録の扱いは [automation の README](../automation/README.md#issue-トリガー) を参照する。

## GitHub テスト用リポジトリで確認する

本番のリポジトリに触れる前に、テスト用の GitHub リポジトリで次を確認する。

1. テスト用リポジトリを clone し、`origin` の fetch・push URL を両方とも `https://github.com/<owner>/<repo>` にする。
2. テスト用の ISSUE を作り、`tool:claude-code` のラベルを付ける（認可された collaborator のアカウントで付ける）。
3. 上の手動実行の手順で、そのリポジトリの ISSUE 番号と、1 の clone（`--checkout`）を指定して 1 件実行する。
4. 標準出力の JSON の `success` が `true` で、`pr_url` の PR が作られていることを確認する。ISSUE に結果のコメントが付くことも確認する。

Docker を使うため、Claude の費用が発生する。ISSUE 本文は外部入力なので、テスト用のリポジトリでだけ試す。
