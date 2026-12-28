# Claude Docker

指定した Git コミットのファイルを使い捨て Docker コンテナに展開し、Claude Agent SDK の実行結果と差分を返す。GitHub ISSUE の設定やログインは単体実行には不要。

## セットアップ

Docker の Linux コンテナ機能、Git、uv、Anthropic API キーを用意する。AI の clone（`workflow/` を含むアンブレラ）のルートで一度だけ入れると、どのフォルダでも `claude-docker` で動く。`skill-tools tools install claude-docker` でも同じものが入る。

```bash
uv tool install --editable workflow/claude-docker
claude-docker build   # イメージ claude-docker:local を clone の Dockerfile から作る（課金なし）
claude-docker init    # ~/.config/claude-docker/config.toml を見本から作る
```

`ANTHROPIC_API_KEY` は、環境変数か `~/.config/claude-docker/.env` に書く（見本は [.env.example](.env.example)）。モデルと上限は [設定例](config.example.toml) を参照。

- コードは clone のものをそのまま使うので、clone は消さない。clone を更新して `Dockerfile` や `claude_docker/` が変わったら、`claude-docker build` をやり直す。
- 入れずに使うなら、アンブレラのルートで `uv sync --locked` のあと `uv run claude-docker …`。設定は clone の中（`workflow/claude-docker/` の `config.toml` と `.env`。どちらも gitignore 済み）に置いてもよい。

### 設定の場所

最初に見つかった 1 つを使い、その場所を標準エラーに出す。

- 設定: `--config` → `CLAUDE_DOCKER_CONFIG` → `~/.config/claude-docker/config.toml` → clone の中の `config.toml`。`--config` と環境変数で指定したものは、無ければ止まり、ほかを探さない
- API キー: 環境変数 → `~/.config/claude-docker/.env` → clone の中の `.env`。空の値は飛ばす
- `XDG_CONFIG_HOME`（絶対パス）があれば、`~/.config` の代わりに使う。`init` は、既に設定があれば上書きせずに止まる
- 作業先のフォルダの設定と `.env` は読まない。他人も書けるリポジトリで、費用の上限などが変わるのを防ぐため

## 単体実行

```bash
claude-docker --source /path/to/repo --revision HEAD \
  --prompt-file /path/to/prompt.txt --model sonnet --output-dir ./claude-result
```

`workflow/` を単体 clone した場合は、そのルートから `uv run --project claude-docker claude-docker ...` を使う。

`--source` は Git 作業ツリーのルート。指定コミットを `git archive` で読み、`--revision` を省略すると HEAD を使う。未コミットのファイルやサブモジュール内部のファイルは渡らない。Git の export 属性が適用される。入力コミットと出力ディレクトリは呼び出し元で選ぶ。

出力先には新規ディレクトリを指定する。

- `result.json` は終了コード、終了理由、セッション ID、最終応答を含む。起動エラーの場合は詳細を含む。
- `run.log` はモデル、ターン数、費用、セッションと終了情報などを記録する。
- `changes.patch` は成功時に変更があれば生成する。調査やレビューに使い、適用先のコミットと変更パスを確認してから適用する。
- 終了コードは成功時に 0、タイムアウト時に 124、その他の失敗時に非ゼロ。変更を返す必要がある呼び出し側はパッチの有無も確認する。

単体の動作確認では、テスト用 Git リポジトリにコミットしたファイルを 1 か所変更するよう、UTF-8 のプロンプトファイルに書く。実行後に `result.json` の `returncode` と `changes.patch` を確認する。ISSUE 経由の PR 作成・返信は [issue-to-pr の運用確認](../issue-to-pr/README.md#github-テスト用リポジトリで確認する)を参照。

## 実行境界

コンテナは非 root、capability なし、読み取り専用のルートファイルシステムで起動する。入力は標準入力で送信し、作業内容は専用の tmpfs へ展開する。ホストのマウントを使わず、Docker ソケットや GitHub 認証情報も共有しない。

Docker のネットワークは無効化する。Claude のローカル HTTP 接続を標準入出力でホストに中継し、ホストが固定の `api.anthropic.com` へ TLS で接続する。中継の対象は Messages API の作成・トークン数確認のみ。API キーはホストで付加する。Claude が使えるツールは `Read`、`Glob`、`Grep`、`Edit`、`Write`。コンテナ内でのシェル実行やテストコマンドは利用できない。

CPU、メモリ、プロセス数、実行時間を制限する。ホストはコンテナ終了後に削除を試み、起動元を強制終了した場合もコンテナ内の期限で終了して Docker が自動回収する。

## 検証

アンブレラのルートから実行する。Docker 結合テストは実 SDK とイメージを使い、API 応答をテスト用に差し替える。

```bash
uv run --locked pytest workflow/claude-docker/tests
CLAUDE_DOCKER_TEST=1 uv run --locked pytest workflow/claude-docker/tests
```
