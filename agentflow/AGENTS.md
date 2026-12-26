# agentflow/ — AI エージェント非依存のワークフロー基盤

3 つのワークフロー（`minimal_agent` / `todo_runner` / `todo_detail_runner`）を、Claude / Codex / Cursor / Copilot（SDK・CLI）/ Cline / Antigravity CLI（`agy`）のどれでも動かす。ワークフローの各コンポーネント（例: `todo_detail_runner` の plan / execute / split）のモデルとコアは `config.toml` で差し替える。

## どこに何があるか

コードは src レイアウトの 2 パッケージ。`src/agentflow/` がコア（CLI・`common/`・`cores/`）、`src/agentflow_workflows/` がそれを使うワークフロー。依存の向きは `agentflow_workflows → agentflow` と `common/ ← cores/` で、コアは個々のワークフローを知らず、entry points（`pyproject.toml`）から見つける。向きは [`test_layering.py`](src/agentflow/test_layering.py) で検査する。todo 駆動の反復（`common/loop.py`・`todo.py` など）はコアの機能として置いている。

| 知りたいこと・触るもの                                                         | 読むもの                                                                             |
| ------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------ |
| ワークフローの一覧・使い方・書き方・足し方                                     | [`agentflow_workflows/`](src/agentflow_workflows/AGENTS.md)                          |
| コアの一覧・確認の状態・契約・足し方。権限・保護・上限・認証は各コアのフォルダ | [`cores/`](src/agentflow/cores/AGENTS.md)                                            |
| 共通層のファイル、設定・`.env`・ログの解決順                                   | [`common/`](src/agentflow/common/AGENTS.md)                                          |
| 実行記録のファイルと `agentflow runs` の読み方                                 | [`common/docs/run-records.md`](src/agentflow/common/docs/run-records.md)             |
| `--commit` / `--verify`                                                        | [`common/docs/commit-and-verify.md`](src/agentflow/common/docs/commit-and-verify.md) |
| 設定キーの説明と推奨構成                                                       | [`config.example.toml`](config.example.toml)（コメントが正）                         |
| ドッグフーディング、モデルの実測の比較                                         | [`dogfood/`](dogfood/README.md)                                                      |

`src/agentflow/` 直下は、CLI の入口 [`cli.py`](src/agentflow/cli.py)（`agentflow <workflow>` / `list` / `runs` / `help` / `--version`）、記録を引く [`runs.py`](src/agentflow/runs.py)、コアごとの記録の読み方 [`core_views.py`](src/agentflow/core_views.py)。

新しい仕様は、それを実装するフォルダの AGENTS.md（長いものはその `docs/`）に書き、ここには案内だけを足す。

## モデルの選び方

- 推奨構成は [`config.example.toml`](config.example.toml) が正。モデル ID はアンブレラの [`registry/models.yaml`](../../registry/models.yaml)（SSOT。選定基準は `maintenance/docs/model-selection.md`）に従い、変えたらアンブレラで `just models-check` を通す。未確認の ID にはコメントに「未確認」と書く
- 各自の `config.toml` は gitignore されているので、見本を変えても変わらない。取り込むなら手で写す

## セットアップ

アンブレラのルートで、使うコアの分だけ準備する。

```sh
cp workflow/agentflow/config.example.toml workflow/agentflow/config.toml   # ~/.config/agentflow/ か作業先の .agentflow/ でもよい
cp workflow/agentflow/.env.example workflow/agentflow/.env                 # API キーを使うコアだけ。~/.config/agentflow/.env でもよい
uv sync --package agentflow --extra claude --extra codex                   # 使う extra は 1 回のコマンドに全部並べる
uv run agentflow list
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
skill-tools tools install agentflow   # claude コアだけ入る。source がローカル clone のときだけ使える
mkdir -p ~/.config/agentflow && cp <AI>/workflow/agentflow/config.example.toml ~/.config/agentflow/config.toml
cd <別のリポジトリ> && agentflow minimal_agent --model <エイリアス>
```

- claude 以外のコアも使うなら、使う extra をすべて並べて入れ直す: `uv tool install --reinstall --editable "<AI>/workflow/agentflow[claude,codex,cursor,copilot]"`。もう一度 `skill-tools tools install`（引数なしも含む）を実行すると extra は `[claude]` だけに戻る
- 使いうるコアの SDK が足りなければ、起動時に入れ直しのコマンドを出して終了コード 1 で止まる
- 作業先だけ設定を変えるなら `<作業先>/.agentflow/config.toml` に置く。API キーは作業先に置かず、`~/.config/agentflow/.env` か環境変数に置く（[設定とログの場所](src/agentflow/common/AGENTS.md#設定とログの場所)）
- editable インストールだけを対象にする（データファイルと cline のブリッジの `node_modules` はソースツリーのものを使う）。ワークフローの登録（`pyproject.toml` の entry points）はインストール時に読まれるので、足したり名前を変えたりしたら上のコマンドで入れ直す。コードの変更だけなら要らない
- 使い方スキルは `skill-tools skills install agentflow-cli` で入れる

## テスト

アンブレラのルートで（単体テストは実 API を呼ばない）:

```sh
uv run pytest workflow/agentflow
pnpm --filter agentflow-cline-bridge test   # cline のブリッジ（Node）
```
