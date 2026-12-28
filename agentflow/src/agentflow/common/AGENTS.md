# common/ — SDK に依存しない共通層

使う側のパッケージ（`agentflow-workflows` など）と cores の両方から import される。common からどちらも import しない（コアは `registry.py` の登録表から名前で引き、遅延 import する）。全体の構成は [`agentflow/AGENTS.md`](../../../AGENTS.md)。

詳しい仕様: [実行記録](docs/run-records.md)、[`--commit` と `--verify`](docs/commit-and-verify.md)、[起動者への質問と承認](docs/ask.md)

## ファイル

- `interface.py` — `AgentRequest` / `AgentResult` / `AgentEvent` / `CoreCapabilities` / `Core`（全コアが継承する ABC。契約は docstring）、`check_core()`（登録時の検査）
- `registry.py` — コア名 → モジュール名の対応表 `CORE_MODULES` と `Registry`
- `config.py` — `config.toml` の読み込み・検証（`[workflows.<name>]` の形は、使う側が `load_config(workflows=)` に `WorkflowSpec` で渡す。コアに個々のワークフロー名は書かない）、`Config.resolve_component()`、`allowed_catalog()`
- `run.py` — `run_agent()`。コアの 1 回実行をシステムプロンプトの前置・保護ファイルの事後検査・タイムアウト・実行ログで包む。質問を使うときは、答えを待つ間タイムアウトを止める
- `loop.py` — `run_loop()` によるエージェントの反復実行・停滞検出・中断。引数は、起動する人が選ぶもの（`LoopOptions`。`resolve_loop_options()` が設定と指定から作る）と、ワークフローが渡す処理と文（`LoopHooks`）の 2 つにまとめる。項目ごとの説明はそれぞれの定義にある。実行全体の費用と時間の上限は、次の反復の記録と `prepare` を始める前に `budget.py` で判定する（`prepare` は引継ぎを消すことがあるため）。`--wait` のやり直しは `retry.py` で判定し、`prepare` を呼び直さず同じ反復の中で行う。`run_loop()` は組み合わせの検査と記録の開始・終了を受け持ち、反復の本体と、反復をまたぐ状態（停滞の回数・最後の検証・使った額）は内部クラス `_Loop` が持つ。使う側は `run_loop()` だけを呼ぶ
- `run_record.py` — 反復ワークフローの起動単位の記録。`new_run_id()`、`RunRecorder`（`<ログディレクトリ>/runs/<run_id>/` の `meta.json`・`events.jsonl`・`iterations/NN/`。`resume_note` を渡すと続きにあたる前の実行を `resumed_from` に残す）、`RunContext`（`run_agent` が `agent.jsonl` の行に入れる `run_id` / `iteration`）
- `git_step.py` — `--commit` の反復ごとのコミット。`check_commit_ready()`（許可した接頭辞のブランチ。既定 `dogfood/`・開始時に差分なし）、`build_message()`（トレーラ付き）、`commit_iteration()`（state ファイルを除いて `git commit --no-verify`）
- `verify.py` — `--verify` の反復ごとの検証。`run_verify()`（`shlex.split`・シェルなし・cwd = workdir・コマンドごとのタイムアウト・最初の失敗で停止）、`VerifyResult`（verify.json / verify.log / トレーラの値）、`failure_prompt()`（次の反復のプロンプトに足す文）
- `ask.py` — 起動者への質問（`LoopOptions.ask`）と承認の依頼（`ApprovalRequest`）の型、置き場 `asks/` の読み書き、実行が生きている印、`run_agent` の見張り、プロンプトに足す文
- `ask_mcp.py` — 質問ツールを配る stdio の MCP サーバー。コアがエージェントの CLI に起動させる。標準ライブラリだけで書く
- `env.py` — `.env` の最小ローダ（`paths.env_files()` を順に全部読む。既存の環境変数・先に読んだ値を優先）
- `paths.py` — 設定・`.env`・ログの場所の解決（`project_root()`・`resolve_config_path()`・`env_files()`・`resolve_log_dir()`・`use_app_dir()`・`.agentflow/.gitignore` の作成・`core_home()`・`state_protected_paths()`）。解決順は[設定とログの場所](#設定とログの場所)
- `process.py` — CLI を子孫ごと止める部品。新しいプロセスグループで起動する引数（`group_options`）と、グループへのシグナル（`terminate_group`・`kill_group`）。待つ順番と秒数はコアが決める。`verify.py` は同期の処理で、Windows では `taskkill` で木をたどるので使わない
- `retry.py` — 失敗した呼び出しを、待ってやり直すか、やめるかの判定（`RetryPolicy`。呼び出し 1 つごとに作る）。利用上限の待ちには回数の上限が無いので、時間の上限と一緒に使う
- `budget.py` — 複数の呼び出しを合わせた費用と時間の上限の判定（`Budget`）。使った額と時間は持たず、使う側が渡す
- `answer.py` — エージェントの最後の発話から JSON を取り出す（`last_json`。使えなければ `OutputError`）のと、聞き直すプロンプト（`ask_again_prompt`）。呼び出しはしない
- `tool_output.py` — コアがツールの結果を 1 つの文字列にする部品（`output_text`）と、呼び出しが見つからない結果に付ける名前
- `protect.py` / `run_log.py` / `validate.py` — 保護ファイル、`agent.jsonl`、検証の小道具
- `fake_core.py` — テスト用のコア
- `test_*.py` — 単体テスト

## 反復で使う側が渡すもの

コアは state ファイルの中身を読まない。中身で決まることは、使う側が次の引数で渡す（`LoopHooks` は `run_loop()` に渡す）。

| 決めること                                                               | 渡し方                                                                                             |
| ------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------- |
| 写しを取り、コミットから外す state ファイル                              | `RunRecorder(state_files=)`                                                                        |
| 前の実行の続きか                                                         | `RunRecorder(resume_note=)`。続きなら表示に添える説明、違えば None                                 |
| 完了したか・前進したか                                                   | `LoopHooks(finished=, made_progress=)`                                                             |
| 完了ではないが、予定の区切りで正常に止まるか                             | `LoopHooks(planned_stop=)`。止まるなら説明を返す（`max_steps`・終了コード 0）                      |
| コミットの件名に載せる、その回に終わったもの                             | `LoopHooks(commit_titles=)`。state の写し `before/`・`after/` のディレクトリを受け取り、名前を返す |
| 上限（回数・費用・時間）・承認待ち・予定の区切りで止まったときに添える文 | `LoopHooks(remaining_message=)`                                                                    |
| 最後の検証の修正反復で何を頼むか                                         | `LoopHooks(fix_call=)`。`--fix-final-verify` に対応するなら渡す                                    |
| やり直し（`--wait`）の前に片付けるもの                                   | `LoopHooks(before_retry=)`。失敗した呼び出しの結果を、やり直した呼び出しのものと取り違えるなら渡す |
| 1 回の上限・タイムアウトに当たっても、前進していれば続ける               | `LoopHooks(continue_after_limit=True)`。前進が無ければ `agent_failed` で止まる                     |
| 起動をまたぐ費用の上限と、次に呼ぶものの額での判定                       | `LoopOptions(spent_usd=)` と `LoopHooks(next_cost_cap=, on_spent=)`                                |
| 書き換えさせないファイル（修正反復も同じ）                               | 返す `IterationCall` の `protected_paths`                                                          |
| 先に進む前に起動者の承認を取る                                           | `prepare` から `ApprovalRequest` を返す（[承認](docs/ask.md#承認)）                                |
| 質問に答えるコマンドの案内                                               | `LoopOptions(ask=AskOptions(start_hint=, question_hint=))`                                         |

## 設定とログの場所

設定・`.env`・ログは作業先（cwd の Git トップレベル。Git の外なら cwd。以下 `<project_root>`）単位で持てる。解決は [`paths.py`](paths.py)。workdir ではなく cwd を基準にするので、`--workdir ./todo` でも `.agentflow/` は 1 か所にまとまる。

解決順（最初に見つかったもの。`.env` だけは全部読む）:

- `config.toml` — `--config` → `AGENTFLOW_CONFIG` → `<project_root>/.agentflow/config.toml` → `$XDG_CONFIG_HOME/agentflow/config.toml`（既定 `~/.config/agentflow/`）→ `<app_dir>/config.toml`。どれも無ければ探した場所を並べて止まる
- `.env` — `<project_root>/.agentflow/.env` → `$XDG_CONFIG_HOME/agentflow/.env` → `<app_dir>/.env` のうち、あるものを全部。先に読んだ値が優先（設定済みの環境変数は上書きしない）
- ログ — `--log-dir` → `AGENTFLOW_LOG_DIR` → `<project_root>/.agentflow/logs/`。`agent.jsonl`・`runs/`・コアの専用 home（`codex_home`・`copilot_cli_home`・`cline_home`）はすべてこの下

`<app_dir>` は、使う側のパッケージが起動時に `paths.use_app_dir()` で登録した自分のフォルダ（`agentflow-workflows` なら `workflow/agentflow-workflows/`）。登録しなければ探さない。コア自身のフォルダは探さない。

そのほかの決まり:

- `config.toml` の `[workflows.<name>]` は起動するワークフローの分だけ書けばよい。無いワークフローを起動するとエラー（書いたテーブルは全キーを検証する）
- 起動時に `設定: … ／ .env: …（読んだもの） ／ ログ: …` を 1 行出す。`meta.json` には `config.path` に加えて `log_dir` を残す
- `.agentflow/` は作るときに `.agentflow/.gitignore`（中身 `*`）を書き、自分で自分を ignore する。利用者が手で作った `.agentflow/`（`config.toml` だけを置いた場合など）にも、起動時（使う側の `preparse_path_args()`）に書く。作業先の `.gitignore` は触らず、`--commit` の起動時検査にも数えられない。守りはこの `.gitignore` だけ（作業先には secretlint も `registry/local-configs.yaml` の検査も効かない）
- workdir と `<project_root>` のどちらかがもう一方を含むとき、`run_agent()` が `.agentflow/config.toml`・`.env`・`.gitignore` を `protected_paths` に足す。pre-deny のコアは読み取りも拒否するが、post-check のコア（codex・cursor）は読み取りを防げない。**API キーは作業先の `.agentflow/.env` ではなく、ユーザー共通の `.env` か環境変数に置く**
- コアの専用 home もログディレクトリの下にある。codex・copilot_cli の専用 home へのログイン（`codex login` / `copilot login`）は、ログディレクトリごとに要る。作業先をまたいで 1 つの home を使うなら `AGENTFLOW_LOG_DIR` で共通のディレクトリを指す
- ドッグフーディングのログは `workflow/agentflow-workflows/logs/` に置く（`--log-dir` で引ける）。この `workflow/` サブモジュールの中で動かすと記録は `workflow/.agentflow/logs/`、アンブレラのルートで動かすとアンブレラの `.agentflow/logs/` になる

## 変更するとき

- SDK を import しない。SDK 固有の処理は `cores/<name>/` に置く
- 設定キーを足したら `agentflow-workflows/config.example.toml` のコメントも更新する（キーの説明はそちらが正）
- `interface.py` を変えたら全コア（`../cores/*/core.py`）と `fake_core.py` を合わせる
- `loop.py` を変えたら `test_loop_endings.py`（終わり方ごとの画面・終了コード・記録の全体）を流す。期待値が変わるなら、整理ではなく振る舞いの変更として扱う
- 反復の選択肢を足すときに直すのは 3 か所: `agentflow-workflows` の `command.py`（コマンドラインの定義と `run_todo_loop()` の組み立て）、`LoopOptions` の項目と説明、使う処理。ランナーの `run()` は `LoopOptions` をそのまま渡すので直さない。選択肢どうしの矛盾は `LoopOptions.__post_init__` で断る
- やり直しのテストは、`run_loop()` の `clock`・`sleep` を差し替えて実際には待たない
- 実行記録のファイル・表示、`--commit` / `--verify`、質問の挙動を変えたら `docs/` の該当文書を更新する

## テスト

アンブレラのルートで `uv run pytest workflow/agentflow/src/agentflow/common`。
