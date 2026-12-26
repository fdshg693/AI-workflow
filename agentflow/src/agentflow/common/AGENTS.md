# common/ — SDK に依存しない共通層

ワークフロー（`agentflow_workflows` など）と cores の両方から import される。common からどちらも import しない（コアは `registry.py` の登録表から名前で引き、遅延 import する）。全体の構成は [`agentflow/AGENTS.md`](../../../AGENTS.md)。

詳しい仕様: [実行記録と `agentflow runs`](docs/run-records.md)、[`--commit` と `--verify`](docs/commit-and-verify.md)

## ファイル

- `interface.py` — `AgentRequest` / `AgentResult` / `AgentEvent` / `CoreCapabilities` / `Core`（全コアが継承する ABC。契約は docstring）、`check_core()`（登録時の検査）
- `registry.py` — コア名 → モジュール名の対応表 `CORE_MODULES` と `Registry`
- `workflow_registry.py` — ワークフローの登録。entry points のグループ `agentflow.workflows` から探し（`discover()`）、宣言 `WorkflowEntry`（起動対象・説明・`WorkflowSpec`）を読む。コアに個々のワークフロー名は書かない
- `config.py` — `config.toml` の読み込み・検証（`[workflows.<name>]` の形は、設定に書かれたワークフローの宣言から引く。`load_config(workflows=)` で直接渡すこともできる）、`Config.resolve_component()`、`allowed_catalog()`
- `run.py` — `run_agent()`。コアの 1 回実行をシステムプロンプトの前置・保護ファイルの事後検査・タイムアウト・実行ログで包む
- `todo.py` — `todo.json` の読み込み・完了数の集計・全完了の判定・残りのタスク数・新しく done になったタスク（コミットの件名用）
- `loop.py` — `run_loop()` によるエージェントの反復実行・停滞検出・中断と、反復・停滞上限の解決。`fix_final_verify`（ワークフローが渡す修正用 `IterationCall` を作るコールバック）を渡すと、全完了の時点で最後の検証が失敗していれば修正反復を 1 回足す（`--fix-final-verify`）
- `run_record.py` — 反復ワークフローの起動単位の記録。`new_run_id()`、`RunRecorder`（`<ログディレクトリ>/runs/<run_id>/` の `meta.json`・`events.jsonl`・`iterations/NN/`。未完了の `todo.json` から起動したら続きにあたる前の実行を `resumed_from` に残す）、`RunContext`（`run_agent` が `agent.jsonl` の行に入れる `run_id` / `iteration`）
- `git_step.py` — `--commit` の反復ごとのコミット。`check_commit_ready()`（許可した接頭辞のブランチ。既定 `dogfood/`・開始時に差分なし）、`build_message()`（トレーラ付き）、`commit_iteration()`（state ファイルを除いて `git commit --no-verify`）
- `verify.py` — `--verify` の反復ごとの検証。`run_verify()`（`shlex.split`・シェルなし・cwd = workdir・コマンドごとのタイムアウト・最初の失敗で停止）、`VerifyResult`（verify.json / verify.log / トレーラの値）、`failure_prompt()`（次の反復のプロンプトに足す文）
- `handoff.py` — `NEXT.md` の読み取りと消去
- `cli.py` — エントリスクリプト共通の設定読み込みとオプション。`preparse_path_args()`（argparse より前に `--config` / `--log-dir` だけを読み、未指定は `paths.py` の解決順で決める。`PathArgs.describe()` が起動時の 1 行）、`workflow_parser()`（`prog` が `agentflow <workflow>` のパーサ）、`recorded_argv()`（meta.json の argv を `agentflow <workflow> ...` にそろえる）
- `env.py` — `.env` の最小ローダ（`paths.env_files()` を順に全部読む。既存の環境変数・先に読んだ値を優先）
- `paths.py` — 設定・`.env`・ログの場所の解決（`project_root()`・`resolve_config_path()`・`env_files()`・`resolve_log_dir()`・`.agentflow/.gitignore` の作成・`core_home()`・`state_protected_paths()`）。解決順は[設定とログの場所](#設定とログの場所)
- `protect.py` / `run_log.py` / `validate.py` — 保護ファイル、`agent.jsonl`、検証の小道具
- `fake_core.py` — テスト用のコア
- `test_*.py` — 単体テスト

## 設定とログの場所

設定・`.env`・ログは作業先（cwd の Git トップレベル。Git の外なら cwd。以下 `<project_root>`）単位で持てる。解決は [`paths.py`](paths.py)。workdir ではなく cwd を基準にするので、`--workdir ./todo` でも `.agentflow/` は 1 か所にまとまる。

解決順（最初に見つかったもの。`.env` だけは全部読む）:

- `config.toml` — `--config` → `AGENTFLOW_CONFIG` → `<project_root>/.agentflow/config.toml` → `$XDG_CONFIG_HOME/agentflow/config.toml`（既定 `~/.config/agentflow/`）→ `workflow/agentflow/config.toml`。どれも無ければ探した場所を並べて止まる
- `.env` — `<project_root>/.agentflow/.env` → `$XDG_CONFIG_HOME/agentflow/.env` → `workflow/agentflow/.env` のうち、あるものを全部。先に読んだ値が優先（設定済みの環境変数は上書きしない）
- ログ — `--log-dir` → `AGENTFLOW_LOG_DIR` → `<project_root>/.agentflow/logs/`。`agent.jsonl`・`runs/`・コアの専用 home（`codex_home`・`copilot_cli_home`・`cline_home`）はすべてこの下

そのほかの決まり:

- `config.toml` の `[workflows.<name>]` は起動するワークフローの分だけ書けばよい。無いワークフローを起動するとエラー（書いたテーブルは全キーを検証する）
- 起動時に `設定: … ／ .env: …（読んだもの） ／ ログ: …` を 1 行出す。`meta.json` には `config.path` に加えて `log_dir` を残す
- `.agentflow/` は作るときに `.agentflow/.gitignore`（中身 `*`）を書き、自分で自分を ignore する。利用者が手で作った `.agentflow/`（`config.toml` だけを置いた場合など）にも、起動時（`preparse_path_args()`）に書く。作業先の `.gitignore` は触らず、`--commit` の起動時検査にも数えられない。守りはこの `.gitignore` だけ（作業先には secretlint も `registry/local-configs.yaml` の検査も効かない）
- workdir と `<project_root>` のどちらかがもう一方を含むとき、`run_agent()` が `.agentflow/config.toml`・`.env`・`.gitignore` を `protected_paths` に足す。pre-deny のコアは読み取りも拒否するが、post-check のコア（codex・cursor）は読み取りを防げない。**API キーは作業先の `.agentflow/.env` ではなく、ユーザー共通の `.env` か環境変数に置く**
- コアの専用 home もログディレクトリの下にある。codex・copilot_cli の専用 home へのログイン（`codex login` / `copilot login`）は、ログディレクトリごとに要る。作業先をまたいで 1 つの home を使うなら `AGENTFLOW_LOG_DIR` で共通のディレクトリを指す
- 旧既定の `workflow/agentflow/logs/`（ドッグフーディングは今もここを使う）の記録は `--log-dir workflow/agentflow/logs` で引ける。この `workflow/` サブモジュールの中で動かすと記録は `workflow/.agentflow/logs/`、アンブレラのルートで動かすとアンブレラの `.agentflow/logs/` になる

## 変更するとき

- SDK を import しない。SDK 固有の処理は `cores/<name>/` に置く
- 設定キーを足したら `agentflow/config.example.toml` のコメントも更新する（キーの説明はそちらが正）
- `interface.py` を変えたら全コア（`../cores/*/core.py`）と `fake_core.py` を合わせる
- 実行記録のファイル・表示、`--commit` / `--verify` の挙動を変えたら `docs/` の該当文書を更新する

## テスト

アンブレラのルートで `uv run pytest workflow/agentflow/src/agentflow/common`。
