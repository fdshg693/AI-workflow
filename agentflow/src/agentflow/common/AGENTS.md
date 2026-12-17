# common/ — SDK に依存しない共通層

workflows と cores の両方から import される。common から workflows・cores を import しない（コアは `registry.py` の登録表から名前で引き、遅延 import する）。全体の構成は [`../AGENTS.md`](../../../AGENTS.md)。

## ファイル

- `interface.py` — `AgentRequest` / `AgentResult` / `AgentEvent` / `CoreCapabilities` / `Core`（全コアが継承する ABC。契約は docstring）、`check_core()`（登録時の検査）
- `registry.py` — コア名 → モジュール名の対応表 `CORE_MODULES` と `Registry`
- `config.py` — `config.toml` の読み込み・検証、`Config.resolve_component()`、`allowed_catalog()`
- `run.py` — `run_agent()`。コアの 1 回実行をシステムプロンプトの前置・保護ファイルの事後検査・タイムアウト・実行ログで包む
- `todo.py` — `todo.json` の読み込み・完了数の集計・全完了の判定・残りのタスク数・新しく done になったタスク（コミットの件名用）
- `loop.py` — `run_loop()` によるエージェントの反復実行・停滞検出・中断と、反復・停滞上限の解決。`fix_final_verify`（ワークフローが渡す修正用 `IterationCall` を作るコールバック）を渡すと、全完了の時点で最後の検証が失敗していれば修正反復を 1 回足す（`--fix-final-verify`）
- `run_record.py` — 反復ワークフローの起動単位の記録。`new_run_id()`、`RunRecorder`（`<ログディレクトリ>/runs/<run_id>/` の `meta.json`・`events.jsonl`・`iterations/NN/`。未完了の `todo.json` から起動したら続きにあたる前の実行を `resumed_from` に残す）、`RunContext`（`run_agent` が `agent.jsonl` の行に入れる `run_id` / `iteration`）
- `git_step.py` — `--commit` の反復ごとのコミット。`check_commit_ready()`（許可した接頭辞のブランチ。既定 `dogfood/`・開始時に差分なし）、`build_message()`（トレーラ付き）、`commit_iteration()`（state ファイルを除いて `git commit --no-verify`）
- `verify.py` — `--verify` の反復ごとの検証。`run_verify()`（`shlex.split`・シェルなし・cwd = workdir・コマンドごとのタイムアウト・最初の失敗で停止）、`VerifyResult`（verify.json / verify.log / トレーラの値）、`failure_prompt()`（次の反復のプロンプトに足す文）
- `handoff.py` — `NEXT.md` の読み取りと消去
- `cli.py` — エントリスクリプト共通の設定読み込みとオプション。`preparse_path_args()`（argparse より前に `--config` / `--log-dir` だけを読み、未指定は `paths.py` の解決順で決める。`PathArgs.describe()` が起動時の 1 行）、`workflow_parser()`（`prog` が `agentflow <workflow>` のパーサ）、`recorded_argv()`（meta.json の argv を `agentflow <workflow> ...` にそろえる）
- `env.py` — `.env` の最小ローダ（`paths.env_files()` を順に全部読む。既存の環境変数・先に読んだ値を優先）
- `paths.py` — 設定・`.env`・ログの場所の解決（`project_root()`・`resolve_config_path()`・`env_files()`・`resolve_log_dir()`・`.agentflow/.gitignore` の作成・`core_home()`・`state_protected_paths()`）。解決順は [`../../../AGENTS.md` の設定とログの場所](../../../AGENTS.md#設定とログの場所)
- `protect.py` / `run_log.py` / `validate.py` — 保護ファイル、`agent.jsonl`、検証の小道具
- `fake_core.py` — テスト用のコア
- `test_*.py` — 単体テスト

## 変更するとき

- SDK を import しない。SDK 固有の処理は `cores/<name>/` に置く
- 設定キーを足したら `../config.example.toml` のコメントも更新する（キーの説明はそちらが正）
- `interface.py` を変えたら全コア（`../cores/*/core.py`）と `fake_core.py` を合わせる

## テスト

アンブレラのルートで `uv run pytest workflow/agentflow/src/agentflow/common`。
