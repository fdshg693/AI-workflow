# agentflow-workflows/ — agentflow を使うワークフロー集

コア [`agentflow`](../agentflow/AGENTS.md) を使う側のパッケージ。5 つのワークフロー（`minimal_agent` / `todo_runner` / `todo_detail_runner` / `plan_runner` / `auto_refactor`）と、それを起動するコマンド `agentflow-workflows`、設定の見本、ドッグフーディングを持つ。ワークフローの各コンポーネント（例: `todo_detail_runner` の plan / execute / split）のモデルとコアは `config.toml` で差し替える。`auto_refactor` だけは、自分のフォルダの `config.toml` を使う。

依存の向きは `agentflow_workflows → agentflow` だけ。コアはこのパッケージを知らない（逆向きの import は、コアの [`test_layering.py`](../agentflow/src/agentflow/test_layering.py) が止める）。

## どこに何があるか

| 知りたいこと・触るもの                              | 読むもの                                                                                     |
| --------------------------------------------------- | -------------------------------------------------------------------------------------------- |
| 人間向けの概要、ワークフローの特徴と使い分け        | [`README.md`](README.md)、[`docs/workflows.md`](docs/workflows.md)                           |
| ワークフローの一覧・使い方・書き方・足し方          | [`src/agentflow_workflows/`](src/agentflow_workflows/AGENTS.md)                              |
| 実行記録の読み方（`agentflow-workflows runs`）      | [`docs/runs.md`](docs/runs.md)                                                               |
| `--ask` と、質問に答える `agentflow-workflows asks` | [`docs/asks.md`](docs/asks.md)                                                               |
| `--commit` / `--verify`                             | コアの [`commit-and-verify.md`](../agentflow/src/agentflow/common/docs/commit-and-verify.md) |
| 設定・`.env`・ログの解決順                          | コアの [`common/`](../agentflow/src/agentflow/common/AGENTS.md#設定とログの場所)             |
| 設定キーの説明と推奨構成                            | [`config.example.toml`](config.example.toml)（コメントが正）                                 |
| 自動リファクタ（アンブレラ専用）                    | [`auto_refactor/`](src/agentflow_workflows/auto_refactor/README.md)                          |
| ドッグフーディング、モデルの実測の比較              | [`dogfood/`](dogfood/README.md)                                                              |

`src/agentflow_workflows/` 直下は、コマンドの入口 [`cli.py`](src/agentflow_workflows/cli.py)（`<workflow>` / `list` / `runs` / `asks` / `help` / `--version`）、ワークフローの一覧 [`entries.py`](src/agentflow_workflows/entries.py)、共通オプションと設定の読み込み [`command.py`](src/agentflow_workflows/command.py)、記録を引く [`runs.py`](src/agentflow_workflows/runs.py)、実行中の質問に答える [`asks.py`](src/agentflow_workflows/asks.py)。

## モデルの選び方

- 推奨構成は [`config.example.toml`](config.example.toml) が正。モデル ID はアンブレラの [`registry/models.yaml`](../../registry/models.yaml)（SSOT。選定基準は `maintenance/docs/model-selection.md`）に従い、変えたらアンブレラで `just models-check` を通す。未確認の ID にはコメントに「未確認」と書く
- 各自の `config.toml` は gitignore されているので、見本を変えても変わらない。取り込むなら手で写す

## セットアップ

アンブレラのルートで、使うコアの分だけ準備する。

```sh
cp workflow/agentflow-workflows/config.example.toml workflow/agentflow-workflows/config.toml   # ~/.config/agentflow/ か作業先の .agentflow/ でもよい
cp workflow/agentflow-workflows/.env.example workflow/agentflow-workflows/.env                 # API キーを使うコアだけ。~/.config/agentflow/.env でもよい
uv sync --package agentflow-workflows --extra claude --extra codex                   # 使う extra は 1 回のコマンドに全部並べる
uv run agentflow-workflows list
```

### コアごとの準備

| コア        | 入れるもの                                                         | 認証                                                                                                  |
| ----------- | ------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------- |
| claude      | extra `claude`                                                     | `ANTHROPIC_API_KEY` か claude CLI のログイン                                                          |
| codex       | extra `codex`                                                      | 専用 home での `codex login`（下）                                                                    |
| cursor      | extra `cursor`                                                     | `CURSOR_API_KEY`                                                                                      |
| copilot     | extra `copilot`                                                    | `COPILOT_GITHUB_TOKEN` などのトークンか Copilot CLI のログイン                                        |
| copilot_cli | `brew install --cask copilot-cli` か `pnpm add -g @github/copilot` | `COPILOT_GITHUB_TOKEN` などのトークンか `gh auth login`。無ければ専用 home での `copilot login`（下） |
| cline       | アンブレラのルートで `pnpm install`（Node 22 以上）                | `[providers.<p>]` の `api_key_env` で指す API キー                                                    |
| agy         | [Antigravity CLI](https://antigravity.google/docs/install)         | `agy auth login` か `GEMINI_API_KEY` など                                                             |

codex と copilot_cli は、ユーザーの設定・認証を引き継がない専用 home をログディレクトリの下に持つ。ログインはログディレクトリごとに要り、ログディレクトリを消すと認証も記録も消える。作業先のルートで:

```sh
mkdir -p .agentflow/logs/codex_home   # codex は CODEX_HOME のディレクトリを作らず、無いと止まる
CODEX_HOME="$(pwd)/.agentflow/logs/codex_home" codex login
COPILOT_HOME="$(pwd)/.agentflow/logs/copilot_cli_home" copilot login
```

### 他のリポジトリで使う

```sh
skill-tools tools install agentflow-workflows   # claude コアだけ入る。source がローカル clone のときだけ使える
mkdir -p ~/.config/agentflow && cp <AI>/workflow/agentflow-workflows/config.example.toml ~/.config/agentflow/config.toml
cd <別のリポジトリ> && agentflow-workflows minimal_agent --model <エイリアス>
```

- claude 以外のコアも使うなら、使う extra をすべて並べて入れ直す: `uv tool install --reinstall --editable "<AI>/workflow/agentflow-workflows[claude,codex,cursor,copilot]"`。もう一度 `skill-tools tools install`（引数なしも含む）を実行すると extra は `[claude]` だけに戻る
- 使いうるコアの SDK が足りなければ、起動時に入れ直しのコマンドを出して終了コード 1 で止まる
- 作業先だけ設定を変えるなら `<作業先>/.agentflow/config.toml` に置く。API キーは作業先に置かず、`~/.config/agentflow/.env` か環境変数に置く（[設定とログの場所](../agentflow/src/agentflow/common/AGENTS.md#設定とログの場所)）
- editable インストールだけを対象にする（データファイルと cline のブリッジの `node_modules` はソースツリーのものを使う）。コアの `agentflow` は依存として、同じく editable で入る。別に入れなくてよい
- 0.2.x までのコマンド名は `agentflow` だった。入れたままの端末では、先に `uv tool uninstall agentflow` をする。設定の場所（`.agentflow/`・`~/.config/agentflow/`）と環境変数（`AGENTFLOW_*`）の名前は変わらない
- 使い方スキルは `skill-tools skills install agentflow-cli` で入れる

## テスト

アンブレラのルートで（実 API は呼ばない）:

```sh
uv run --directory workflow/agentflow-workflows pytest -n 4 --dist worksteal   # 2 分ほど。ほとんどは auto_refactor（Windows では skip する）
uv run --directory workflow/agentflow-workflows pytest --ignore src/agentflow_workflows/auto_refactor   # ほかのワークフローだけ
```
