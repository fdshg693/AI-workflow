# agentflow/ — AI エージェント非依存のワークフロー基盤

`claude-wrapper` の 3 ワークフロー（`minimal_agent` / `todo_runner` / `todo_detail_runner`）を、Claude / Codex / Cursor / Copilot（SDK・CLI）/ Cline / Antigravity CLI（`agy`）のどれでも動かせるようにするための置き場。ワークフローの各コンポーネント（例: `todo_detail_runner` の plan / execute / split）を、設定ファイルでエージェントごと差し替えられる。

各ワークフローで使うコアは `config.toml` のモデルカタログとコンポーネント設定から選べる。

## モデルの選び方

- 推奨構成は [`config.example.toml`](config.example.toml) が正（既定は Claude の `sonnet`、`todo_detail_runner` の候補は `haiku` / `sonnet` / `opus`）。コピーすればそのまま推奨構成で動く
- サンプルのモデル ID（コメントの他コアの例を含む）は、アンブレラの [`registry/models.yaml`](../../registry/models.yaml)（モデル選定の SSOT。選定基準は `maintenance/docs/model-selection.md`）に従う。ID を変えたらアンブレラで `just models-check` を通す。未確認の ID はサンプルのコメントに「未確認」と書く
- claude コアの `id` は `registry/models.yaml` の完全な ID（`claude-haiku-5-5` / `claude-sonnet-5-6` / `claude-opus-5-6`）。`fable` は models.yaml に無いのでエイリアスのまま。解決後の実 ID は `result.json` の `model` で確かめる
- 各自の `config.toml` は gitignore されているので、サンプルを変えても変わらない。2026-12 の更新（既定 `haiku` → `sonnet`、`sonnet[1m]`・`opus[1m]` の削除、他コアの例の ID 更新、claude コアの完全な ID 化、Sonnet・Opus の 5.6 化、copilot_cli・cline・agy・codex の上限の引き上げ）を取り込むなら手で写す。agy は合計にキャッシュの読み取りを含めるようになったので、以前の例の上限（20 万トークン）のままだと正常な反復が止まりうる
- 下の各コアの節にある日付付きの実 API 確認記録は当時の ID のまま残す（書き換えると事実と食い違う）

## 構成と依存の向き

```
workflows/<workflow>/  ──→  common/  ←──  cores/<name>/
```

- [`common/`](src/agentflow/common/AGENTS.md) — SDK に依存しない共通層。workflows と cores から import される。common は両者を import しない（コアは `common/registry.py` の登録表から名前で引き、遅延 import する）
  - `interface.py` — `AgentRequest` / `AgentResult` / `AgentEvent` / `CoreCapabilities` / `Core`（全コアが継承する ABC。契約は docstring）
  - `registry.py` — コア名 → モジュール名の対応表 `CORE_MODULES`
  - `config.py` — `config.toml` の読み込み・検証、`Config.resolve_component()`（モデル・上限の確定）、`allowed_catalog()`（planner への提示とタスクの `model` の検証）
  - `run.py` — `run_agent()`。コアの 1 回実行を、システムプロンプトの前置・保護ファイルの事後検査・タイムアウト・実行ログで包む。ワークフローはコアの `run()` を直接呼ばずにこれを使う
  - `protect.py` / `run_log.py` / `validate.py` / `paths.py` — 保護ファイル、`agent.jsonl`、検証の小道具、設定・`.env`・ログの場所の解決（[設定とログの場所](#設定とログの場所)）
  - `todo.py` — `todo.json` の読み込み・完了数の集計・全完了の判定
  - `loop.py` — `run_loop()` によるエージェントの反復実行・停滞検出・中断と、反復・停滞上限の解決
  - `run_record.py` — 反復ワークフローの実行記録（`run_id`・`<ログディレクトリ>/runs/<run_id>/`）。[実行記録](#実行記録)
  - `git_step.py` — `--commit` の反復ごとのコミット（起動時の検査・トレーラ付きメッセージ・`git commit --no-verify`）。[反復ごとのコミット](#反復ごとのコミット--commit)
  - `verify.py` — `--verify` の反復ごとの検証（コマンドの実行・結果・失敗をプロンプトに足す文）。[反復ごとの検証](#反復ごとの検証--verify)
  - `handoff.py` — `NEXT.md` の読み取りと消去
  - `fake_core.py` — テスト用のコア（台本どおりにファイルを書き、決まった結果を返す）
  - `cli.py` — エントリスクリプト共通の設定読み込みとオプション（`--config` / `--log-dir` の事前パース・`--model` / `--workdir` / `--max-iterations` / `--max-turns` / `--max-stagnant` / `--commit` / `--verify` / `--require-verify` / `--fix-final-verify` / `--verify-timeout`）と、todo 系ワークフロー共通の main の本体 `run_todo_loop()`
- [`cli.py`](src/agentflow/cli.py) — 単一コマンド `agentflow`（`[project.scripts]`）。`agentflow <workflow> [args...]` は第 1 引数で登録表を引き、残りの引数をワークフローの `main(argv)` にそのまま渡す。ほかに `agentflow list`（登録済みワークフローと説明）・`agentflow runs list|show`・`agentflow help [<workflow>]`・`agentflow --version`（`pyproject.toml` の版数）
- [`runs.py`](src/agentflow/runs.py) — 実行記録を引く CLI（`agentflow runs list` / `show`）。[実行記録](#実行記録)
- [`core_views.py`](src/agentflow/core_views.py) — 実行記録の、コアごとに違う読み方（セッションの全文の開き方・使用量・トークンの内訳・ツールの失敗）。表示は `runs.py`。SDK の無い環境でも読めるよう、`cores/` は import しない
- [`dogfood/`](dogfood/README.md) — ドッグフーディングの改善ネタ（`backlog.md`）と評価（`findings/<run_id>.md`）。[ドッグフーディング](#ドッグフーディング)
- [`cores/<name>/`](src/agentflow/cores/AGENTS.md) — 各 SDK をラップするコア。`CORE` を公開し、`parse_config` / `parse_provider` / `parse_limits` / `parse_options` でコア固有の設定を検証し、`run()` の中で SDK を遅延 import する
- [`workflows/<workflow>/`](src/agentflow/workflows/AGENTS.md) — ワークフロー本体。コード一式は `src/agentflow/` の `agentflow` パッケージ（src レイアウト）。外からは `agentflow.common` / `agentflow.cores` / `agentflow.workflows.<workflow>` で import し、ワークフロー内の兄弟モジュールは相対 import にする。起動は `agentflow <workflow>`（登録表は [`workflows/registry.py`](src/agentflow/workflows/registry.py)）。CLI を入れずに `python -m agentflow.workflows.<workflow>.<workflow>` でも起動できる。非 editable インストールでは `todo.json.example` などのデータファイルと cline bridge の `node_modules` が同梱されない（editable インストールだけを対象にする）
  - [minimal_agent](src/agentflow/workflows/minimal_agent/AGENTS.md) — 1 回だけ問い合わせる動作確認。コンポーネント `agent`
  - [todo_runner](src/agentflow/workflows/todo_runner/AGENTS.md) — todo.json / NEXT.md 駆動の反復。コンポーネント `worker`
  - [todo_detail_runner](src/agentflow/workflows/todo_detail_runner/AGENTS.md) — detail・タスクごとの model 付きの反復。コンポーネント `plan` / `execute` / `split`

## ワークフローの書き方

- 新しいワークフローは [`workflows/registry.py`](src/agentflow/workflows/registry.py) の `WORKFLOWS` に 1 行（名前 → `module:main` と 1 行説明）登録し、`main(argv: Sequence[str] | None = None) -> int` を公開する。名前に予約語（`list` / `runs` / `help`）は使えない
- `main(argv)` は `common.cli.preparse_path_args(argv)` で `--config` / `--log-dir` を先に読んでから `load_config_or_exit(paths.config, workflow=WORKFLOW)` を呼び（そのワークフローの `[workflows.<name>]` が無ければ `--help` でも終了する）、パーサは `common.cli.workflow_parser(WORKFLOW, 説明)` で作る（`prog` が `agentflow <workflow>` になり、`--config` / `--log-dir` が `--help` に出る）。`run()` には `log_file=paths.log_file` と `argv=recorded_argv(WORKFLOW, argv)` を渡す
- コアの `run()` は直接呼ばず、`config.resolve_component(workflow, component, task_model=, cli_model=)` で決めたものを `common.run.run_agent()` に渡す
- 反復するワークフローは `common.loop.run_loop()` を使う。各回の準備と結果の処理をワークフロー側で定義し、`run_loop()` に渡す
- 反復するワークフローは `common.run_record.RunRecorder` を作って `run_loop(recorder=)` に渡す（[実行記録](#実行記録)）
- プロンプトにツール名（Read / Bash など）を書かない。「作業ディレクトリ内のファイルの読み書きだけ、シェルは使わない」と中立に書き、`resolved.core.capabilities.tool_guidance` を足す
- アプリ専用のファイルは `protected_paths` で渡し、戻り値の `violations` で違反を判定する
- 書き込みを一部のファイル・フォルダに限りたいときは `writable_paths` を渡す（読めるまま書けなくする。`protected_paths` は読むことも拒否する）
- 見せるものを絞りたいときは `readable_paths` を渡す（その外の読み取りと検索を拒否する。`protected_paths` はファイルしか受け付けず、同じ名前の別のファイルまで拒否する）
- テストは `load_config(path, registry=Registry(modules={}, cores={...: FakeCore(...)}), workflows={...})` で作った設定で、実 API を呼ばずに行う
- 共通の振る舞いを追加したら、[`workflows/test_contract.py`](src/agentflow/workflows/test_contract.py) にテストケースを足し、その振る舞いを共有する全ワークフローで `run()` を通して検証する

| 機能                                                                        | 置き場所                                                                                                 |
| --------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------- |
| エージェントの 1 回の呼び出しに共通する処理（保護、タイムアウト、ログなど） | [`common/run.py`](src/agentflow/common/run.py)                                                           |
| 反復の進行、上限、停滞、異常終了の処理                                      | [`common/loop.py`](src/agentflow/common/loop.py)                                                         |
| 実行記録（`run_id`・実行ディレクトリ・反復ごとの state の写し）             | [`common/run_record.py`](src/agentflow/common/run_record.py)                                             |
| 反復ごとのコミット（`--commit`）                                            | [`common/git_step.py`](src/agentflow/common/git_step.py)                                                 |
| 反復ごとの検証（`--verify`）                                                | [`common/verify.py`](src/agentflow/common/verify.py)                                                     |
| `todo.json` の読み込み・完了判定、`NEXT.md` の読み取り・消去                | [`common/todo.py`](src/agentflow/common/todo.py)、[`common/handoff.py`](src/agentflow/common/handoff.py) |
| プロンプト、TODO の更新方針、detail・split・`RESULT.json` などの固有処理    | `workflows/<workflow>/`                                                                                  |

複数のワークフローで同じ振る舞いを共有するときは `common/` に実装し、各ワークフローから使う。

## 設定とログの場所

設定・`.env`・ログは作業先（cwd の Git トップレベル。Git の外なら cwd。以下 `<project_root>`）単位で持てる。解決は [`common/paths.py`](src/agentflow/common/paths.py)。workdir ではなく cwd を基準にするので、`--workdir ./todo` でも `.agentflow/` は 1 か所にまとまる。

| 何            | 解決順（最初に見つかったもの。`.env` だけは全部読む）                                                                                                                                                                         |
| ------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `config.toml` | `--config` → `AGENTFLOW_CONFIG` → `<project_root>/.agentflow/config.toml` → `$XDG_CONFIG_HOME/agentflow/config.toml`（既定 `~/.config/agentflow/`）→ `workflow/agentflow/config.toml`。どれも無ければ探した場所を並べて止まる |
| `.env`        | `<project_root>/.agentflow/.env` → `$XDG_CONFIG_HOME/agentflow/.env` → `workflow/agentflow/.env` のうち、あるものを全部。先に読んだ値が優先（設定済みの環境変数は上書きしない）                                               |
| ログ          | `--log-dir` → `AGENTFLOW_LOG_DIR` → `<project_root>/.agentflow/logs/`。`agent.jsonl`・`runs/`・コアの専用 home（`codex_home`・`copilot_cli_home`・`cline_home`）はすべてこの下                                                |

- `config.toml` の `[workflows.<name>]` は起動するワークフローの分だけ書けばよい。無いワークフローを起動するとエラー（書いたテーブルは全キーを検証する）
- 起動時に `設定: … ／ .env: …（読んだもの） ／ ログ: …` を 1 行出す。`meta.json` には `config.path` に加えて `log_dir` を残す
- `.agentflow/` は作るときに `.agentflow/.gitignore`（中身 `*`）を書き、自分で自分を ignore する。利用者が手で作った `.agentflow/`（`config.toml` だけを置いた場合など）にも、起動時（`preparse_path_args()`）に書く。作業先の `.gitignore` は触らず、`--commit` の起動時検査にも数えられない。守りはこの `.gitignore` だけ（作業先には secretlint も `registry/local-configs.yaml` の検査も効かない）
- workdir と `<project_root>` のどちらかがもう一方を含むとき、`run_agent()` が `.agentflow/config.toml`・`.env`・`.gitignore` を `protected_paths` に足す。pre-deny のコアは読み取りも拒否するが、post-check のコア（codex・cursor）は読み取りを防げない。**API キーは作業先の `.agentflow/.env` ではなく、ユーザー共通の `.env` か環境変数に置く**
- コアの専用 home もログディレクトリの下に移った。codex・copilot_cli の専用 home へのログイン（`codex login` / `copilot login`）は、ログディレクトリごとに要る。作業先をまたいで 1 つの home を使うなら `AGENTFLOW_LOG_DIR` で共通のディレクトリを指す
- 旧既定の `workflow/agentflow/logs/` は移さない。古い記録は `agentflow runs list --log-dir workflow/agentflow/logs` で引ける。この `workflow/` サブモジュールの中で動かすと記録は `workflow/.agentflow/logs/`、アンブレラのルートで動かすとアンブレラの `.agentflow/logs/` になる

## 実行記録

反復するワークフロー（`todo_runner` / `todo_detail_runner`）は、起動ごとに `run_id`（`YYYYMMDDTHHMMSSZ-<workflow>-<4 桁の 16 進>`、UTC）を振り、起動時と終了時に 1 行で表示する。`agent.jsonl` の各行には `run_id` / `iteration` / `workdir` が入る（`minimal_agent` と、この機能より前の行では `run_id` は null か欠けている）。

実行ディレクトリは `log_file` の親の `runs/<run_id>/`（既定 `<project_root>/.agentflow/logs/runs/`。[設定とログの場所](#設定とログの場所)）。

全完了は反復の後（コミットの後・停滞判定の前）に `run_loop` の `finished` で判定する。上限の回に最後のタスクを終えても `all_done`・exit 0 で終わり、確かめるだけの反復ディレクトリは作らない。`stop.json` が書かれるのは、起動時点で全完了しているときと、todo_detail_runner の `prepare` が中断を返したときだけ。

`max_iterations` で止まったときは、`todo.json` の残りのタスク数と「`todo.json` を残したまま同じ目標・同じ `--workdir` で起動し直すと続きから始まる」ことを表示する。起動し直したとき `--max-iterations` は残りの分でよい。

未完了の `todo.json` がある状態で起動すると、同じログディレクトリの記録から、ワークフローと workdir の実パスが一致し `stop_reason` が `all_done` 以外の最新の実行を探し、`meta.json` の `resumed_from` に残す（起動時に `続き: <run_id>` と出し、`runs show` の冒頭にも出す）。見つからなければ null。この機能より前の記録には項目が無い。

| ファイル                                       | 中身                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| ---------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `meta.json`                                    | 目標・argv・workdir・`config.toml` のパスと SHA-256（中身は写さない）・`log_dir`・開始時の Git の `head` / `branch` / `common_dir`（workdir が Git 管理下のときだけ）・上限・使ったコンポーネントのエイリアスとコア・`configured_models`（todo_detail_runner だけ。設定から決まるコンポーネントごとのエイリアス。`--model` で上書きした実行・todo_runner では null）・`resumed_from`（続きにあたる前の `run_id`。無ければ null）・開始/終了時刻・`exit_code`・`stop_reason`（`all_done` / `prepare_stopped` / `agent_failed` / `stagnant` / `max_iterations` / `commit_failed` / `cancelled` / `error`）・`error`・合計（反復数・`cost_usd`・トークン。`cost_usd` が null のコアが混じると合計も null） |
| `events.jsonl`                                 | エージェントの進捗イベント。1 行に `ts` / `iteration` / `kind` / `text`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| `iterations/NN/before/`                        | `prepare` の前の state ファイル（todo_runner は `NEXT.md` が `prepare` で消えるので、その前の中身が残る）                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| `iterations/NN/agent/`                         | エージェントの直後の state ファイル（todo_detail_runner の `RESULT.json` は `after_run` で消えるので、ここに残る）                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| `iterations/NN/after/`                         | `after_run` の後（異常終了の回は `run_agent` の後）の state ファイル                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| `iterations/NN/prompt.md` / `system_prompt.md` | 実際に渡したプロンプト                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| `iterations/NN/result.json`                    | `AgentResult` の要約（コンポーネント・エイリアス・コア・status・terminal_reason・model・session_id・num_turns・usage・cost_usd・violations・extra）。`limits` はその回に使ったコアの上限（`limits.<core>`。`--max-turns` の上書き後の値で、省略した任意の上限は入らない。0.2.31 以前の記録には無い）。`--fix-final-verify` の修正反復だけ `fix_final_verify: true`                                                                                                                                                                                                                                                                                                                                      |
| `iterations/NN/commit.json`                    | `--commit` のときだけ。`hash` / `subject` / `files_changed` / `insertions` / `deletions`。差分が無かった回は `null`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| `iterations/NN/verify.json` / `verify.log`     | `--verify` のときだけ。`verify.json` は `ok`・`timeout_s`・`duration_s`・コマンドごとの `command` / `exit_code` / `duration_s` / `timed_out` / `error`・`tail`（失敗したコマンドの出力の末尾 60 行・4000 文字）。`verify.log` は全出力                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| `iterations/NN/stop.json`                      | `prepare` がエージェントを呼ばずに止めた回だけ。`{"reason": "all_done" \| "prepare_stopped"}`（起動時点で全完了・todo_detail_runner の `todo.json` の破損など）。この機能より前の記録には無い                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |

ID を通知するコアでは、タイムアウト時も判明済みの `session_id` を `agent.jsonl` と `result.json` に残す。

欠けたファイルがありうる: `prepare` が 0/1 を返した回は `before/` と `stop.json` だけ、コアが例外を投げた回は `result.json` と `agent/` / `after/` が無い。古い実行ディレクトリの掃除は無い（ログディレクトリの `runs/` ごと消せばよい）。

### 反復ごとのコミット（`--commit`）

`todo_runner` / `todo_detail_runner` に `--commit` を付けると、各反復の後（`after_run` と state の写しの後、異常終了の判定の前）で workdir 配下の差分を `git commit --no-verify` する。ドッグフーディング用で、既定では無効。

- 起動できるのは、workdir が Git のワークツリーで、ブランチが許可した接頭辞（既定 `dogfood/`）で始まり、state ファイル（`todo.json` / `NEXT.md` / `RESULT.json`）以外に未コミットの変更が無く、リポジトリ全体でステージ済みの変更も無いときだけ。満たさなければ実行ディレクトリを作らずに exit 1
- 許可する接頭辞は `config.toml` の省略可能な表 `[git]` の `commit_branch_prefixes`（文字列の配列、既定 `["dogfood/"]`）で変えられる。空の配列・空文字は拒否する（全ブランチで動いてしまうため）。0.2.2 より前の agentflow はこの表を未知のキーとして拒否する
- ステージは `git add -A -- . ':(exclude)<state ファイル>'`（cwd = workdir）。workdir の外と state ファイルはコミットしない（state の推移は実行ディレクトリの写しで追う）
- 異常終了・違反の回もコミットしてから中断する。キャンセル（Ctrl+C）の回はコミットしない。コミットに失敗したら `stop_reason = commit_failed` で中断
- 件名は `dogfood(<workflow>): iter <N> <新しく done になったタスク名、無ければ outcome>`。本文のトレーラは `Run-Id:` / `Iteration:` / `Component:` / `Model:` / `Outcome:`（`success` / `failed` などの status、違反があれば `violation`）/ `Verify:`（`--verify` のときだけ。`pass (<コマンド数>)` か `fail (<何番目>/<実行数>: <終了コード N・タイムアウトなど>)`）
- 作成者は Git の設定のまま。`Co-Authored-By` は付けない（取り込むときに `committing` スキルで正規のコミットを作る）
- 実行からコミットへは `git log --all --grep "Run-Id: <run_id>"`、反復からは `iterations/NN/commit.json`

### 反復ごとの検証（`--verify`）

`todo_runner` / `todo_detail_runner` に `--verify "<コマンド>"`（複数回指定可）を付けると、各反復の後（`after_run` と state の写しの後、コミットの前）でアプリがコマンドを workdir を cwd にして順に実行する。ドッグフーディング用で、既定では無効。

- コマンドは `shlex.split` で分け、シェルを通さない。環境変数は `env KEY=VALUE cmd` の形で渡す。引用符の閉じ忘れなどは起動時に引数エラー
- 最初に失敗したコマンドで止める。コマンドごとの上限は `--verify-timeout`（秒、既定 600）。超えたらプロセスグループごと（Windows は `taskkill /T` で子孫ごと）止めて失敗にする
- 検証コマンドがファイルを書き換えてもよい（`ruff format` など）。書き換えは直後のコミットに入る
- 失敗したら、出力の末尾を次の反復のプロンプトの末尾に「前回の検証結果（失敗）」として足す（`iterations/NN/prompt.md` にも残る）。直前の反復の失敗だけで、持ち越さない
- システムプロンプトの末尾に、検証コマンドの一覧と「アプリが各反復の後に実行し、失敗を次の反復に渡す。テストの実行・確認だけのタスクは作らない」を足す（`common/verify.py` の `verify_guidance`。`--verify` が無ければ足さない）。成功は伝えない
- 失敗しても実行は止めず、前進判定にも使わない。異常終了の回も検証して記録する
- 最後の検証が失敗したまま全タスクが完了したら、完了の行の後に「警告: 最後の検証が失敗したまま全タスクが完了しました（<コマンド> — <終了コードなど>）」と出す。終了コードは既定では 0 のまま（`all_done` と 0 を前提にしたスクリプトのため）
- `--require-verify`（`--verify` が要る。無ければ起動時に引数エラー）を付けると、そのとき終了コードを 1 にする。`stop_reason` は `all_done` のまま。起動時点で全完了なら、検証を 1 回走らせて終了コードを決める（その回の `iterations/01/` に `stop.json` と `verify.json` が並ぶ）
- `--fix-final-verify`（`--verify` が要る。無ければ起動時に引数エラー。`--require-verify` と組み合わせ可）を付けると、反復の中で全タスクが完了した時点で最後の検証が失敗していて、`--max-iterations` に余りがあれば、次の番号で「検証の失敗を直すことだけ」をする反復を 1 回だけ足す（`common/loop.py` の `fix_final_verify`）。プロンプトは各ワークフローの修正用の文（`todo.json` は変えない・新しいタスクを作らない）に、通常どおり失敗の出力を足したもの。`todo.json` は `protected_paths` に入る。モデルは todo_runner は `worker`、todo_detail_runner は最後の反復と同じもの
  - 修正反復では `after_run`・完了判定・前進判定をしない。その後の検証の結果だけで終わり方が決まる（通れば 0。失敗なら上と同じ警告で、`--require-verify` なら 1）。`stop_reason` は `all_done`、異常終了なら `agent_failed`
  - 起動時点で全完了のとき（`prepare` が 0）と、上限の回に全完了したときは足さない（後者は「上限に達しているため修正の反復はしません」と出す）。修正の余地を残すなら `--max-iterations` をタスク数より 1 つ以上多めに取る
  - 記録: `result.json` に `fix_final_verify: true`、`--commit` なら件名 `iter <N> 最後の検証の修正 <outcome>` とトレーラ `Fix-Final-Verify: yes`。`runs show` は OUTCOME に `（修正）` を添え、その回の検証を最後の検証として扱う
- エージェントにはシェルを見せないままだが、検証コマンド（pytest など）はエージェントが書き換えたコード（`conftest.py` を含む）をユーザーの権限で実行する。使い捨ての worktree・自分のリポジトリ・安いモデルの範囲で使う。コマンドと出力はプロンプトに入るので、秘密情報を含む・出すコマンドは渡さない
- リポジトリの外の worktree では、アンブレラの設定を明示する（`-c <アンブレラ>/pyproject.toml --rootdir <worktree>`、`ruff --config <アンブレラ>/pyproject.toml`）。editable で入っているパッケージ（`automation` / `issue_to_pr` など）は `env PYTHONPATH=<worktree>/<pkg>` を付けないとメインのチェックアウトのコードを import する

### 記録の読み方（`agentflow runs`）

`agent.jsonl` や実行ディレクトリを直接 grep せず、`agentflow runs`（`runs.py`。CLI を入れていなければアンブレラの venv で `uv run agentflow runs` か `uv run python -m agentflow.runs`）で読む:

```sh
agentflow runs list [--limit N] [--workflow todo_runner]      # 新しい順。run_id・開始時刻・反復数・stop_reason・合計コスト・目標
agentflow runs show <run_id|前方一致|末尾の16進>              # meta の要約と反復ごとの表（コンポーネント・モデル・outcome・新しく done になった数・使用量・コスト・session_id・コミット・検証）・最後の NEXT.md
agentflow runs show <run_id> --iteration N [--events] [--prompt]  # state の差分（before→agent→after）・結果・イベント・渡したプロンプト
```

- どのコマンドも `--json` で切り詰めなしの機械向け出力、`--log-dir`（ワークフローと同じ解決順）か `--log-file` で別の `agent.jsonl`（とその親の `runs/`。worktree 側の agentflow のログなど）を読める
- セッションの全文は読み込まず、`show` の末尾に開き方を出す。claude コアは `uv run --project <アンブレラ> agent-logs show claude:<session_id>`、agy コアは `uv run --project <アンブレラ> agent-logs show antigravity:<session_id>`（思考・ツール呼び出し・結果まで読める）。codex は `AGENT_LOGS_CODEX_DIR=<専用 home> uv run --project <アンブレラ> agent-logs show codex:<session_id>` を出す（実データの読み出しを確認済み。思考は記録される範囲のみ）。copilot_cli は専用 home の `session-state/<session_id>/events.jsonl`、cline は `<ログディレクトリ>/cline_home/<session_id>.jsonl` のパスを出す。未対応のコアは `--iteration N --events` を見る
- `meta.json` の Git の `common_dir` が残っていれば、`git log --all --grep` でトレーラ `Run-Id: <run_id>`（反復ごとのコミット）と `Dogfood-Run: <run_id>`（取り込んだコミット）を探して出す
- `meta.json` の `configured_models` と、反復で実際に使ったエイリアスが違えば、表の前に「注意: components.<c>.model=<設定> だが、反復 NN は <使ったもの> で実行された」と出す（タスクの `model` が設定より優先されるため。`--json` では `model_mismatches`）
- 表の DONE は、その反復の `before/` と `after/` の `todo.json` を比べて新しく done になった数（`+N`。`after/todo.json` が無い・壊れている回は `-`）。2 以上の反復があれば表の下に「警告: 反復 NN で N 件まとめて done」と出す（止めはしない）。`--json` では反復ごとの `newly_done`（タスク名のリスト、数えられない回は null）
- 表の USED は、そのコアの上限が数えている単位での使用量と上限（agy は `24/80 steps`、codex は `21/120 items`、cline は `38/40 iterations`、copilot_cli・copilot・cursor は `21/80 turns`）。`result.json` に `limits` の無い古い記録は値だけ、値が無ければ `-`。claude は `21 turns` と値だけ出す。`num_turns` は並列のツール呼び出しも数えるので、`max_turns` を超えても上限の超過ではない
- トークンは「新規の入力・キャッシュの読み取り・出力」に分けて、冒頭の「合計」と `--iteration` に出す（`--iteration` では `max_total_tokens` も並べる）。claude の新規の入力はキャッシュの書き込みを含む。cursor・copilot（入力にキャッシュの読み取りを含むかが未確認）と、`usage` のキーが欠けた記録は合計だけで、そういう反復が混じる実行の「合計」も合計だけにする。内訳が分かるコアの合計は内訳の和なので、キャッシュの読み取りを合計に含めていなかった 0.2.30 以前の agy の記録では、`--json` の `total_tokens` より大きい
- ツールの失敗があれば、表の下に「ツールの失敗: 反復 02 で 7 件（replace_in_file 7）」と出す。`--iteration` では 0 件も出す。copilot_cli は件数だけ。失敗を記録しないコア（claude・codex・cursor・copilot）と `timeout` の回は「記録なし」
- 表の VERIFY は `pass` / `fail` に要約を括弧で添える。失敗なら `verify.json` の `commands` から、失敗したコマンドと終わり方（`make lint — 終了コード 2`・タイムアウト・起動できません）。成功なら `tail` の最後の空でない行（前後の `=` を除く。pytest なら `185 passed, 1 skipped in 3.2s`）。`commands` の無い古い記録は失敗でも `tail` の最後の行
- `stop_reason` が `all_done` で、最後に検証した反復の検証が失敗していれば、表の下に「警告: 最後の検証（反復 NN）が失敗したまま全タスクが完了しました」と出す
- `after/` を持つ最後の反復の `after/NEXT.md` が空でなければ、`show` の末尾に「最後の NEXT.md」として先頭 20 行を出す（`--json` では `final_next` に全文）。エージェントが最後のタスクの後に書いた引継ぎで、最終報告として書かせたものではない
- 表の OUTCOME が `stop: <reason>` の回は `prepare` がエージェントを呼ばずに止めた回（`stop.json`）。`none` の回は `result.json` も `stop.json` も無い回（コアが例外を投げた、またはこの機能より前の記録で `prepare` が止めた回）

## ドッグフーディング

`todo_runner` にこのリポジトリのコード（agentflow 自身を含む）を直させ、ワークフローの改善点を集める。手順はスキル [`agentflow-dogfood`](../.claude/skills/agentflow-dogfood/SKILL.md)（`scripts/dogfood.py` が使い捨ての worktree `dogfood/<slug>` を作り、その worktree のコードの `todo_runner` を `PYTHONPATH=<worktree>/agentflow/src` の `python -m` で `--commit --verify` 付きで起動する。設定・`.env` はメインのチェックアウトの `agentflow/config.toml`・`.env`、ログは `--log-dir agentflow/logs`）。改善ネタと findings は [`dogfood/`](dogfood/README.md)。

## コアを足す手順

1. `cores/<name>/core.py` に `Core[Config, Provider, Limits, Options]` を継承したクラスを書き、`__init__.py` で `CORE` を公開する。守ること（parse_* と run() の決まり）は `common/interface.py` の `Core` の docstring にある。`capabilities` は SDK の能力に合わせる
2. `common/registry.py` の `CORE_MODULES` と、`cores/test_core_contract.py` の依存の区分のどれか 1 つに足す。Python の SDK はコアのクラス属性 `sdk_module`（import する名前）・`sdk_extra`（extra 名）を書く（契約テストの `SDK_MODULES` はそこから作る）、Node のブリッジは `NODE_BRIDGES`、CLI のバイナリを子プロセスで起動するコアは `CLI_BINARIES`。契約テストが新しいコアにもかかる
3. SDK を `pyproject.toml` の extra に足し、SDK が無いときはどの extra が要るかをエラーで出す
   - SDK が Node 専用のとき（例: cline）は、extra の代わりに `cores/<name>/bridge/` に pnpm のパッケージを置いてアンブレラの `pnpm-workspace.yaml` に登録し、Python のコアから子プロセスとして起動する。契約テストでは `sdk_module` を書かずに `NODE_BRIDGES` に足し、依存が無いときのエラーに `pnpm install` を入れる。`provider` が必須のコアは `requires_provider = True` にする（設定の読み込みで止まる）
   - 手元の CLI を子プロセスで起動するコア（例: copilot_cli、agy）は、依存が extra でも pnpm でもなく、CLI のバイナリになる。場所は `[cores.<name>] command`（既定はコマンド名）で変えられるようにし、`shutil.which` は `run()` の中だけで呼んで、無ければインストール方法を添えた `RuntimeError` にする。契約テストは `CLI_BINARIES`（コア名 → 既定のバイナリ名）に足す。テストは偽の CLI のスクリプトを `command` に指定し、本物の CLI を起動しない
4. `config.example.toml` のコメント（`limits.<core>` のキーなど）と、この AGENTS.md のコア一覧を更新し、ネイティブの記録の置き場と `core_views.py` の開き方（`TRANSCRIPT_CORES`）を決める
5. `core_views.py` の `CORE_VIEWS` に、使用量の単位と上限のキー・トークンの内訳の式・ツールの失敗のキーを足す（漏れは `test_runs.py` が検出する）

## コア一覧

| コア                                                   | extra     | 状態                                                                                                                          |
| ------------------------------------------------------ | --------- | ----------------------------------------------------------------------------------------------------------------------------- |
| [claude](src/agentflow/cores/claude/core.py)           | `claude`  | 実 API で確認済み（2026-11-25。3 ワークフローと todo.json の拒否）                                                            |
| [codex](src/agentflow/cores/codex/core.py)             | `codex`   | 実 API で確認済み（2026-11-25。3 ワークフロー・Claude との混在・todo.json の事後検査）                                        |
| [cursor](src/agentflow/cores/cursor/core.py)           | `cursor`  | SDK スタブで確認済み。実 API は未確認                                                                                         |
| [copilot](src/agentflow/cores/copilot/core.py)         | `copilot` | SDK スタブで確認済み。実 API は未確認                                                                                         |
| [copilot_cli](src/agentflow/cores/copilot_cli/core.py) | （CLI）   | 実 API で確認済み（2026-12-04。CLI 1.0.119。3 ワークフロー・Claude との混在・todo.json の読み書きの拒否・上限・タイムアウト） |
| [cline](src/agentflow/cores/cline/core.py)             | （pnpm）  | 実 API で確認済み（2026-11-26。3 ワークフロー・Claude との混在・保護・上限・中断）                                            |
| [agy](src/agentflow/cores/agy/core.py)                 | （CLI）   | 実 CLI で確認済み（2026-12-04。Windows・3 ワークフロー・Claude との混在・保護・上限・タイムアウト・`runs.py`）                |

### cores/claude

- `access` ごとに `tools=` でモデルに見せるツールを列挙する（read-only: Read/Glob/Grep、workspace-write: ＋Write/Edit）。Bash は見せない。`permission_mode = acceptEdits`、`setting_sources = []`（設定では変えない）
- `strict_mcp_config = True` で MCP サーバーを読み込ませない。claude CLI のログインで動かすと、`setting_sources = []` でもアカウントのコネクタ（Gmail・Calendar など）のツールがモデルに見え、1 回あたり約 4.7 万トークンを使っていた（2026-12-25 に実測）
- `max_buffer_size` を 32MB にしている。SDK の既定（1MB）では、約 390KB を超える画像を Read しただけで `CLIJSONDecodeError` になる。CLI が画像を base64 で 1 行に 2 回入れるため（2026-12-26 に実測）
- `protected_paths` は 2 段で事前に拒否する。PreToolUse フック（`file_path` / `path` / `notebook_path` と、Grep・Glob の `glob` / `pattern`）と、`disallowed_tools` の `Read(./todo.json)` / `Edit(./todo.json)`。後者はディレクトリ全体への Grep からも保護ファイルを外す。さらに共通層の事後検査が重なる
- `writable_paths`（`run_agent()` の引数。既定は制限なし）を渡すと、その外への Write / Edit を PreToolUse フックで拒否する。読み取りは制限しない。リンクと `..` は解決してから比べ、名前だけの一致では判定しない。対応するコアは今は claude だけ（`capabilities.write_scope`）で、ほかのコアに渡すと `ValueError`
- `readable_paths` を渡すと、その外の Read / Glob / Grep（と編集）を PreToolUse フックで拒否する。パスを省いた検索は作業ディレクトリの読み取りとみなし、`..` を含む glob は拒否する。対応するコアは今は claude だけ（`capabilities.read_scope`）で、ほかのコアに渡すと `ValueError`。拒否するのはツールの呼び出しだけなので、信用できない文字列はプロンプトに入れず、範囲の中のファイルとして渡す（`@パス` の展開は対象外で、未確認）
- `ResultMessage.subtype` が `error_max_turns` / `error_max_budget_usd` なら `limit_exceeded`、`success` かつ `is_error = false` だけ `success`、ほかは `failed`
- SDK はエラーの `ResultMessage` のあとに `ResultError` を投げる。結果を受け取っていれば例外を捨てて `AgentResult` を返す（費用と終了理由が残る）。受け取る前の例外は再送出する
- `failed` のうちサービス側の理由は `AgentResult.error_kind` に入る（`agent.jsonl` と `result.json` にも残る）。HTTP 429 か `RateLimitEvent` の `rejected` は `usage_limit`（解ける時刻が分かれば `retry_at`）、5xx は `overloaded`、401 は `auth`。待つ・やり直す判断は呼び出し側がする（今の 3 ワークフローは `failed` として止まる）。ローカルの模擬 API で見た値（2026-12-23）で、本物の利用上限では未確認
- ログの `extra` に旧版の `init_model` / `canonicalModel` / `subtype` / `is_error` と、`stop_reason` / `sdk_duration_ms` / `permission_denials` を残す。`usage` はトークン数と `total_tokens`
- モデル: SDK は同梱の Claude Code（`claude_agent_sdk/_bundled/claude --version`）を使い、PATH の `claude` は使わない。エイリアス（`sonnet` など）の解決先はその版で決まり、0.2.134 同梱の 2.1.226 では退役した Sonnet 5 の旧 ID になった。0.2.201 同梱の 2.1.354 と完全な ID で `claude-sonnet-5-6`・`claude-opus-5-6` を確認（2026-12-22）
- 認証: `provider` を付けないエイリアスは環境変数の `ANTHROPIC_API_KEY`（`.env` は `common/cli.py` が読み込む。既存の環境変数を優先）を使い、無ければ SDK が claude CLI のログインに頼る。`[providers.<p>]` を付けると `api_key_env` の環境変数が必須になる

### cores/codex

- `thread_start(cwd=workdir, sandbox=read_only|workspace_write, approval_mode=deny_all, developer_instructions=system_prompt, ephemeral=False, config=...)`。`config` で `/tmp`・`$TMPDIR` への書き込みとネットワークを外し、専用 home の `config.toml` から入るフック・アプリ（MCP コネクタ）・プラグイン・画像生成・goal・ブラウザ・Web 検索を切る（Claude の `setting_sources = []` に当たる）。`multi_agent_v1__*`（サブエージェント）は切れずに残るが、同じサンドボックスの中で動く
- `approval_mode = deny_all` は必須。既定の `auto_review` はサンドボックス外への昇格（`/tmp` への書き込みなど）を自動で承認してしまう
- シェルは外せない（`can_disable_shell = false`）。`features.shell_tool = false` で `exec_command` は消えるが、読み取りツールが無くなりファイルを読めなくなる。`tool_guidance` で「読み取り専用のコマンドに限り可、作成・編集は apply_patch」と補う。書き込みはサンドボックスで作業ディレクトリに限られる
- 保護は事後検査だけ（`protection = post-check`）。`thread_start(config=)` で入れた PreToolUse フックは「未信頼」として実行されない。事後検査で戻せるのは書き換えだけで、シェルでの `todo.json` の読み取りは防げない
- `limits.codex`: `max_items`（`item/completed` の数）/ `max_total_tokens`（`thread/tokenUsage/updated` の `total.total_tokens`）。超えたら `interrupt()` して `limit_exceeded`。USD は取れないので `cost_usd` は常に null、`num_turns` も null（item 数は `extra.items`）
- タイムアウトは共通層が `thread_start` からターン完了までをまとめて強制する。キャンセル時は遮蔽したスコープで `interrupt()` と app-server の終了をする
- `turn.status` が `completed` なら `success`、`failed` / `interrupted` は `failed`、`turn/completed` が来なければ `failed`（`no_result`）。`model` は `model/rerouted` があればその先、無ければ `thread.read()` のモデル
- 専用の `<ログディレクトリ>/codex_home` に rollout を保存し、`CODEX_HOME` と `CODEX_SQLITE_HOME` を子プロセスに指定する。`extra.codex_home` に場所を記録する。プロンプトやツール結果を含むため取り扱いに注意する
- 認証は専用 home で独立して `codex login` を行う。`provider` を付けたエイリアスは起動時にエラー

実 API での確認（課金あり）:

```sh
agentflow minimal_agent
agentflow todo_runner "俳句を3つ作り haiku1.txt〜haiku3.txt に書く" --workdir <dir>
```

### cores/cursor

- `CURSOR_API_KEY` で認証する。モデルの variant はコンポーネントの `options.cursor.variant` で渡す。
- 読み取り専用では read / grep / glob / ls を許可する。書き込み可の場合は edit を加える。shell と task は除外する。
- SDK には edit のパスを制限する引数がない。作業ディレクトリを cwd に渡し、作業範囲はプロンプトで指示する。保護ファイルは共通層が事後検査し、変更があれば元に戻す（`protection = post-check`）。
- usage 通知数がターン上限を超えた時点、または累計トークンが上限に達した時点で実行をキャンセルする。usage 通知はターン後に届くため、ターン上限を 1 つ超えることがある。
- 終了後に SDK から請求額を取得できた場合は、セントから換算した USD をログに記録する。

### cores/copilot

- GitHub Copilot の認証は `COPILOT_GITHUB_TOKEN` → `GH_TOKEN` → `GITHUB_TOKEN` → Copilot CLI のログインの順に選ぶ。ログインの可否は `use_logged_in_user` で設定する。BYOK はエイリアスの `provider` と、そのプロバイダの `api_key_env` で指定する。
- シェルを除外し、保護パスへのアクセスを PreToolUse フックで拒否する（`protection = pre-deny`）。権限コールバックは作業ディレクトリ内への書き込みのみ許可し、読み取り専用の場合は書き込みを拒否する。
- ターン開始の通知数と usage 通知の累計トークンを監視し、セッションの中断 API で上限を適用する。

### cores/copilot_cli

- 手元の `copilot` コマンド（GitHub Copilot CLI。CLI 1.0.119 で確認、ツール名は 1.0.125 で再確認）を、`run()` のたびに `--prompt=<text> --output-format json` の非対話モードで 1 回起動し、stdout の JSONL を読んで結果を正規化する。コマンドは `[cores.copilot_cli] command`（既定 `copilot`）。ファイルの役割と出力の読み方は [cores/copilot_cli/AGENTS.md](src/agentflow/cores/copilot_cli/AGENTS.md)
- SDK コア `copilot` との選び分け: extra を入れず、手で使っている CLI とその認証・バージョンで動かしたいなら `copilot_cli`。SDK のフック・権限コールバックでツール呼び出しごとに判定したいなら `copilot`
- 実行ごとに新しい uuid4 を `--session-id` に渡す（resume しない）。`-C` と子プロセスの cwd を作業ディレクトリにし、`--add-dir` / `--allow-all` / `--allow-all-paths` / `--allow-all-urls` / 共有系のフラグは使わない
- ツール: `--allow-all-tools` と `--available-tools` の組み合わせで、モデルに見せるツールを絞る（read-only: `view` / `glob`、workspace-write: ＋`create` / `edit` / `apply_patch`）。shell・Web・ask_user・サブエージェントは見せない
  - モデル系統でツール名が違う（CLI 1.0.125 で確認）。Claude 系は `create` / `edit`、GPT 系は `apply_patch` だけが出る。`--available-tools` は知らない名前を黙って無視するので、系統を判定せず両方を並べる（BYOK も同じ）
  - 検索ツール（Claude 系の `grep`、GPT 系の `rg`）は見せない。`read(<path>)` の拒否は検索ツールの引数のパスにしか効かず、ディレクトリ全体の検索で保護ファイル（`todo.json`・`.agentflow/.env` など）の中身が返るため。読み取りは `view`（ディレクトリの一覧とファイルの中身）と `glob` で行う
  - Claude 系の `create` は親フォルダを作れない（`Parent directory does not exist`）。シェルを見せると `read` / `write` の拒否をすり抜けるので（`shell(mkdir)` の部分許可でもリダイレクトと読み取り専用コマンドが通る）、フォルダを作る手段は渡さない。`tool_guidance` で「新しいフォルダが要るときは `apply_patch` を使うか、既存のフォルダに置く」と伝える。GPT 系の `apply_patch` は親フォルダを作る
  - `minimal_agent` の疎通は読み取り専用なので、編集ツールが渡っているかは分からない。編集の確認は `todo_runner` で行う
- 保護: `protected_paths` を `--deny-tool` の `read(<path>)` / `write(<path>)` で事前に拒否する（`protection = pre-deny`）。作業ディレクトリ内は相対パスで書く（macOS の `/tmp` → `/private/tmp` で絶対パスが一致しないため）。さらに共通層の事後検査が重なる
- システムプロンプトは CLI に専用のフラグが無いので、共通層がプロンプトの先頭に前置する（`system_prompt = "prepend"`）
- ユーザー設定から切り離す: 専用の `COPILOT_HOME`（`<ログディレクトリ>/copilot_cli_home`）で動かし、`--no-custom-instructions` / `--disable-builtin-mcps` / `--no-auto-update` / `--sync-session=off` / `--no-ask-user` を付ける。親の環境から `COPILOT_HOME` / `COPILOT_ALLOW_ALL` / `COPILOT_MODEL` / `COPILOT_PROVIDER_*` などを外し、名前が `KEY` / `TOKEN` / `SECRET` / `PASSWORD` で終わる環境変数を `--secret-env-vars` に入れる。`--log-dir` は `<home>/agentflow-logs/<session_id>`
- `limits.copilot_cli`: `max_turns`（`assistant.turn_start` の数。ツールを 1 回呼ぶたびに 1 ターン増えるので、Claude の `max_turns` より大きめにする。`minimal_agent` でも 5〜6）/ `max_total_tokens`（入力＋出力の累計）が必須。入力トークンは stdout に出ないので、専用 home の `session-state/<id>/events.jsonl` の `session.usage_record` を `assistant.message` ごとに読み足す。超えたら子プロセスを止めて `limit_exceeded`。`--max-ai-credits`（最小 30 のソフト上限）は使わない
- 停止: キャンセル（タイムアウトを含む）・上限超過では SIGTERM を送り、5 秒で終わらなければプロセスグループごと kill する（Windows は `CREATE_NEW_PROCESS_GROUP`）。stdin は渡さない（パイプの stdin はプロンプトに足されるため）
- 結果: `result` イベントの `exitCode` が 0 なら `success`、それ以外は `failed`（`exit_code_<N>`）、`result` が来なければ `failed`（`no_result`。stderr の末尾と認証の案内を `extra` に残す）。`cost_usd` は常に null。`extra` に `cli_version` / `premium_requests` / `session_events`（CLI のネイティブの記録）/ `log_dir` / `copilot_home`
- 認証: `COPILOT_GITHUB_TOKEN` → `GH_TOKEN` → `GITHUB_TOKEN` → GitHub CLI のログイン（`gh auth login`）→ 専用 home 内の `copilot login`。ユーザーの `~/.copilot` のログインは引き継がない。BYOK はエイリアスの `provider` で `[providers.<p>]` の `type`（openai / azure / anthropic / google）・`base_url`・`api_key_env`・`wire_api`・`azure_api_version` を `COPILOT_PROVIDER_*` に渡す（BYOK の実 API は未確認）
- プロンプトはコマンドライン引数で渡すので、プロセス一覧から見える。OS の引数長の上限を超えたら文字数入りの `RuntimeError` にする

実 API での確認（2026-12-04、macOS・CLI 1.0.119・`claude-haiku-4.5`・認証は GitHub CLI のログイン）。`copilot-haiku` を Copilot CLI のエイリアスにし、`todo_detail_runner` は `allowed_models = ["haiku", "copilot-haiku"]`、plan は Claude の `haiku`、execute は `copilot-haiku` にした。以下は `workflow/agentflow/` から実行する（`minimal_agent` は cwd が作業ディレクトリ）。

```sh
agentflow minimal_agent --model copilot-haiku "input.txt を読んで答え、hello.txt を作って"
agentflow todo_runner "俳句を3つ作り、haiku1.txt、haiku2.txt、haiku3.txt に1句ずつ書く" --workdir "$(mktemp -d)" --model copilot-haiku
agentflow todo_detail_runner "タスクを1件だけ作る: todo.json を読んで要約し hello.txt に書く。detail は false、model は copilot-haiku" --workdir "$(mktemp -d)"
```

- 3 ワークフローとも `success`（todo_runner は 3 反復で `all_done`）。入力トークンはセッションの記録から読めた
- 読み取り専用では `view` / `grep` / `glob` しか呼ばれず、`hello.txt` は作られなかった。ただしモデルが「作成した」と架空のシェル出力付きで答えることがある（結果の文面ではなくファイルで確かめる）
- `todo.json` は `read(todo.json)` / `write(todo.json)` の両方で拒否された（`view` / `edit` が `denied`。ツールは `/private/var/...` の絶対パスを渡したが、相対の規則が効いた）。`violations` は空
- `max_turns` 超過と `max_total_tokens` 超過はどちらも `limit_exceeded`（前者は SIGTERM で止まり returncode 143）。タイムアウト（8 秒）は CLI 側に `abort` が記録されて止まり、`copilot` のプロセスは残らなかった
- 止めた実行は `result` が来ないので `premium_requests` は null。Windows・BYOK は未確認

### cores/cline

- SDK（`@cline/agents@0.2.0`）が Node 専用なので、`run()` のたびに Node のブリッジ（`cores/cline/bridge/bridge.mjs`）を子プロセスとして起動し、stdin/stdout の JSON Lines で 1 回分の要求を送る。プロトコルは [cores/cline/AGENTS.md](src/agentflow/cores/cline/AGENTS.md)。Node は `[cores.cline] node`（既定 `node`、22 以上）
- システムプロンプトの指定がない場合、簡単な質問には直接答えるよう指示する。読み取り専用の `minimal_agent` には書き込みツールを渡さない
- ツールはブリッジ内の自前ツールだけを `Agent` に渡す（read-only: `read_file` / `list_files` / `grep_search`、workspace-write: ＋`write_file` / `replace_in_file`）。シェルは無い。`toolPolicies` は渡さない（全ツール有効・自動承認で、承認待ちで止まらない）
- 作業ディレクトリの外（絶対パス・`..`・シンボリックリンク経由も `realpath` で判定）と `protected_paths` へのアクセスは、ツールのエラー結果で事前に拒否する（`protection = pre-deny`）。`list_files` / `grep_search` の結果からも保護ファイルを外す。さらに共通層の事後検査が重なる
- ツールの失敗は `[tool]` の進捗に表示し、実行結果の `extra.tool_errors` にツール名とエラーメッセージを残す。事前に拒否した操作では `violations` は空のまま
- `limits.cline`: `max_iterations`（SDK の `maxIterations`）/ `max_total_tokens`（`usage-updated` の入力＋出力の累計）が必須、`max_cost_usd` は任意。トークン・費用の上限を超えたら abort して `limit_exceeded`。`maxIterations` の超過は SDK のエラーメッセージで判別して `limit_exceeded`
- 費用: SDK は未報告のコストを 0 として集計する。`cline-pass` はカタログ単価が 0 なので `cost_usd` は常に 0 で、`max_cost_usd` は効かない。上限はトークンに頼る
- `completed` → `success`、`failed`・結果が来ない・ブリッジの異常終了 → `failed`。キャンセル時は遮蔽したスコープで `abort` を送り、最大 5 秒 `result` を待ってから stdin を閉じ、終わらなければ kill する
- SDK はプロバイダの一時的なエラーをターンごとに最大 3 回リトライする（待ちは最大 1+2+4 秒）。リトライの通知は `[cline] ...` の進捗として出る
- ログ: `num_turns` は `iterations`、`model` は null（解決後のモデル ID は SDK から取れない。指定 ID は `catalog_id` に残る）。`extra` に `iterations` / `agentId` / `runId` / `sessionId` / `sdk_status` / `error` / `bridge_startup_ms` / `sdk_version` / `provider_id`
- 全文記録は `<ログディレクトリ>/cline_home/<session_id>.jsonl` に保存し、開始時に ID を通知する。ツール結果や prompt を含むため取り扱いに注意する。思考はプロバイダが提供した分だけ記録し、提供されなかった場合は終了行に `reasoningAvailable: false` を残す。`~/.cline` は使わない。
- 認証: エイリアスに `provider` が必須（無いと設定の読み込みでエラー）。`[providers.<p>]` の `provider_id`（`cline-pass` / `openai-compatible` など）・`api_key_env`（必須）・`base_url`（任意）。キーは親が環境変数（`.env` を含む）から読み、`run` 要求の中でブリッジに渡す
- 起動モードは単発起動だけ（常駐モードは作らない）。再計測（2026-12-04、`cores/cline/bench_startup.py --with-mock --count 5`）: 起動→`ready` は p50 283 ms / p95 319 ms、初回実行の上乗せは 22 ms。基準の 1.5 秒を下回る。実 API では TLS の接続確立が加わる。

- 実 API での起動計測では、起動と初回実行の上乗せの合計が初回 1.68 秒、単独での再計測では −0.30 秒と 0.17 秒だった。API 応答時間のばらつきがあり、単独の 2 回は基準の 1.1 秒未満だったため単発起動を継続する

実 API の確認では `minimax` を ClinePass のエイリアス（ID は `cline-pass/minimax-m3.1-flash`。2026-12-16 に `cline-pass/minimax-m3` は `model not found` だった）にし、`todo_detail_runner` の `allowed_models` に `haiku` と `minimax` を指定した。計画は Claude の `haiku`、実行は Cline の `minimax` を選ぶ。以下は `workflow/agentflow/` から実行する。

```sh
agentflow minimal_agent --model minimax
agentflow todo_runner "俳句を3つ作り、haiku1.txt、haiku2.txt、haiku3.txt に1句ずつ書く" --workdir "$(mktemp -d)" --model minimax
agentflow todo_detail_runner "hello.txt に hello と書くタスクを1件作る。detail は false、model は minimax" --workdir "$(mktemp -d)"
```

読み取り専用の確認では、作成を頼んだ `hello.txt` は生成されず、書き込みツールが使えない旨を応答した。Windows は未確認。

2026-12-20 に、別リポジトリの TypeScript / Vue のファイル分割を `todo_runner` で実行した（`@cline/agents` 0.2.0）。`cline-pass/glm-5.3`（2 実行）と `cline-pass/minimax-m3.1-flash` は最後の検証が pass し、手直しは無かった。1 反復の最大は 38 回・850,592 トークン（minimax。`replace_in_file` の失敗が多かった）。比較は [dogfood/model-comparison.md](dogfood/model-comparison.md)。

### cores/agy

- Antigravity CLI バイナリ（`agy`、`[cores.agy] command` で差し替え可、既定 `agy`）を子プロセス実行する（追加の Python extra・pnpm 依存は不要）。`--input-format stream-json --output-format stream-json --disable-slash-commands --model <model_id> [--effort <effort>] --settings <一時 JSON>` で起動し、プロンプトは `stdin` に 1 行の JSON（`{"event":"user","message":{"content": ...}}`）として渡してすぐ閉じる（Windows のコマンドライン長・改行・先頭 `-` の問題を回避）。一時 JSON は終了時に削除する
- `--system-prompt` フラグが無いため `system_prompt = "prepend"` とし、共通層がプロンプト先頭へ付与する
- 権限・保護は一時 `--settings` JSON の `permissions.deny`（常に `Deny > Ask > Allow`）で事前に拒否する（`can_disable_shell = true`、`protection = "pre-deny"`）。常時 `command(*)`・`mcp(*)`・`read_url(*)`・`execute_url(*)` を拒否し、`read-only` では `agentMode = ""` と `write_file(*)` 拒否、`workspace-write` では `agentMode = "accept-edits"`・`toolPermission = "request-review"`・`allowNonWorkspaceAccess = false`・`enableTerminalSandbox = false`・`artifactReviewPolicy = "always-proceed"`・`disableSlashCommands = true` を設定する。`protected_paths` は `workdir` 配下なら相対 POSIX パス、外なら絶対 POSIX パスに変換し、`read_file(<path>)` と `write_file(<path>)` の両方を `deny` に入れる（`write_file(<path>)` ルールは `write_file` だけでなく `edit_file` も事前拒否することを実 CLI で確認済み）。さらに共通層の事後検査が重なる
- 制約: 既存のグローバル／ワークスペースのフック・スキル・ルールは `--settings` からは完全には遮断できない（スラッシュコマンドのみ `--disable-slash-commands` で無効化）。受信フック `agent_mailbox` だけは、子プロセスに `AGENT_MAILBOX_DISABLE=1` を渡して止める（フック側で無人実行を見分けられないため）
- `limits.agy`: `max_steps`（完了した `agent_response` / `tool` ステップ数）と `max_total_tokens`（`step_update` の累計と `result.usage` の両方で判定）が必須。上限に達したら子プロセスを終了して `limit_exceeded` を返す。合計は入力＋キャッシュの読み取り＋出力で、コアが計算する（思考は出力に含まれるので足さない）。CLI の `total_tokens` はキャッシュの読み取りを含まないので使わない。0.2.30 以前の記録の合計は CLI の値のままで、キャッシュの読み取りを含まない。`cost_usd` は取得できないため常に null
- `options.agy`: `effort`（`low / medium / high / xhigh / max`、省略可）。ベーススラッグ専用で、`gemini-helium-low` のような effort 付きモデルスラッグと別値の `--effort` を併用すると CLI が衝突エラーになる
- 認証: 事前の `agy auth login` または `GEMINI_API_KEY` 等の環境変数を使う。`provider` は非対応（エイリアスに付けると設定読み込み時にエラー）
- ログ・セッション: `init` から `conversation_id`（`session_id`）と `model`、`result` から `num_turns`・`usage` を記録する。反復ワークフローのセッション全文は `runs.py show` が出す `agent-logs show antigravity:<session_id>` で参照できる

実 CLI での確認（2026-12-04、Windows / `agy` 1.5.23）では `agy-hydrogen`（`gemini-4-hydrogen-low`）を使い、`todo_detail_runner` は `plan` に Claude `haiku`、`execute` に `agy-hydrogen` を割り当てた混在構成で完走した。今の見本のエイリアスは `agy-helium`（`gemini-helium`）で、同じ確認は次のコマンドで行う（アンブレラのルートから実行する）。

```sh
uv run agentflow minimal_agent --model agy-helium
uv run agentflow todo_runner "俳句を2つ作り、haiku1.txt と haiku2.txt に1句ずつ書く" --workdir <dir> --model agy-helium
uv run agentflow todo_detail_runner "hello.txt に hello と書くタスクを1件作る。detail は false、model は agy-helium" --workdir <dir> --model haiku
```

読み取り専用の確認では `write_file(*)` が事前拒否されてファイルは生成されず、保護ファイル（`todo.json`）では `read_file`・`write_file`・`edit_file` のいずれも事前拒否されて `violations` は空だった。極小の `max_steps` / `max_total_tokens` で `limit_exceeded`、短い `timeout_seconds` で `timeout` となり子プロセス `agy.exe` が残留しないこと、`options.agy.effort = "low"`（ベーススラッグ `gemini-4-hydrogen`）および `runs.py` / `agent-logs show antigravity:<session_id>` も確認済み。

2026-12-20 に、Linux でも `gemini-4-hydrogen`（`options.agy.effort` は `low` と `medium`）で別リポジトリの TypeScript / Vue のファイル分割を `todo_runner` で実行し、どちらも最後の検証が pass して手直しは無かった。1 反復の最大は 24 ステップ・213,168 トークン（キャッシュの読み取りを含む）。比較は [dogfood/model-comparison.md](dogfood/model-comparison.md)。

同じ日に `gemini-helium` も確認した（Linux / `agy` 1.6.1）。effort を付けない ID と `options.agy.effort = "low"` の `minimal_agent` が成功し、記録の `model` は `gemini-helium` だった。`todo_runner`（`low` と `medium`）で Python の不具合の修正と関数の整理をさせると、どちらも最後の検証に通り、`low` だけが複雑度の条件を外した。1 反復の最大は 11 ステップ・148,426 トークン。helium の effort の既定は `high` なので、`medium` を明示して使う。

## セットアップ

```sh
cp config.example.toml config.toml   # または ~/.config/agentflow/ か作業先の .agentflow/ に置く。設定キーの説明は config.example.toml のコメントが正
cp .env.example .env                 # 使うコアの API キーだけ埋める（codex は不要）。~/.config/agentflow/.env でもよい
uv sync --package agentflow --extra claude --extra codex   # 使うコアの extra を入れる（アンブレラのルートで）
mkdir -p .agentflow/logs/codex_home   # codex は CODEX_HOME のディレクトリを作らず、無いと止まる
CODEX_HOME="$(pwd)/.agentflow/logs/codex_home" codex login  # アンブレラのルートで codex を使うとき（ログディレクトリごとに要る）
pnpm install                         # cline を使うとき（アンブレラのルートで。Node 22 以上）
agy auth login                       # agy を使うとき（事前に https://antigravity.google/docs/install から導入。GEMINI_API_KEY 等でも可）
```

Codex の専用 home はユーザーの設定・認証を引き継がない。ログディレクトリを消すと認証と rollout も消える。

Cursor / Copilot を使うときは、アンブレラのルートでそれぞれ `uv sync --package agentflow --extra cursor` / `uv sync --package agentflow --extra copilot` を実行する。複数のコアを使う場合は 1 回のコマンドに必要な extra をすべて指定する。

Copilot CLI のコア（`copilot_cli`）は extra が要らない。`copilot` を入れ（`brew install --cask copilot-cli` または `pnpm add -g @github/copilot`）、トークン（`.env` の `COPILOT_GITHUB_TOKEN` など）か `gh auth login` を用意する。どちらも無いときは 作業先のルートで `COPILOT_HOME=.agentflow/logs/copilot_cli_home copilot login` を実行する。このログインは専用 home に保存されるので、ログディレクトリを消すと消える。

Copilot SDK は初回実行時に GitHub Releases から Copilot CLI を取得する。事前取得は `uv run --package agentflow --extra copilot --locked python -m copilot download-runtime`、既存の CLI バイナリを使う場合は `COPILOT_CLI_PATH` で指定する。

### 他のリポジトリで使う

```sh
skill-tools tools install agentflow   # claude コアだけ入る。source がローカル clone のときだけ使える
agentflow list                        # 登録済みワークフロー
mkdir -p ~/.config/agentflow && cp <AI>/workflow/agentflow/config.example.toml ~/.config/agentflow/config.toml
cd <別のリポジトリ> && agentflow minimal_agent --model <エイリアス>
```

- claude 以外のコアも使うなら、使う extra をすべて並べて入れ直す。skill-tools を使わずに入れるときも同じコマンドでよい

  ```sh
  uv tool install --reinstall --editable "<AI>/workflow/agentflow[claude,codex,cursor,copilot]"
  ```

- `skill-tools tools install agentflow`（引数なしの `tools install` も含む）をもう一度実行すると、extra は `[claude]` だけに戻る。ほかのコアを使っていたら上のコマンドで入れ直す
- 起動時（`--help` を除く。エージェントを呼ぶ前）に、そのワークフローのコンポーネントが使いうるコア（`model`・`allowed_models`・`--model` から決まる）の SDK が入っているかを確かめ、足りなければ終了コード 1 で止める。案内には足りない extra と入っている extra を合わせた入れ直しのコマンド（`uv tool install --reinstall --editable "<agentflow のパス>[...]"` と `uv sync --package agentflow --extra ...`）が出る。使わないコアの extra は要求しない。検査は `common/cli.py` の `check_core_dependencies`、各コアの判定は `Core.missing_dependency()`
- 使い方スキルは `skill-tools skills install agentflow-cli` で入れる
- 作業先だけ設定を変えるなら `<project_root>/.agentflow/config.toml` に置く（手で作ってよい。`.agentflow/.gitignore` は agentflow が書く）。API キーは `~/.config/agentflow/.env` か環境変数に置く（[設定とログの場所](#設定とログの場所)）
- editable なのでワークフローを足しても入れ直しは要らない（`workflows/registry.py` に 1 行足すだけ）。extra を変えたときだけ上のコマンドで入れ直す
- cline コアは editable インストールでだけ動く（bridge の `node_modules` はアンブレラで `pnpm install` したソースツリーにある）
- アンブレラの中で CLI を入れずに使うなら `uv run agentflow <workflow>`

### 旧 `claude-wrapper` の設定を移行する

1. [`config.example.toml`](config.example.toml) を `agentflow/config.toml` にコピーする。既に作成済みの場合はそのファイルを編集する。
2. 旧 `config.toml` の `[models]` の `default` と、各エイリアスの `id`・`note`・`role` を移し、各エイリアスに `core = "claude"` を追加する。既存の `todo.json` で使うエイリアス名を維持する。
3. Claude CLI のログインを使う場合は、エイリアスの `provider` と対応する空の `[providers.<name>]` を省略する。API キーや独自エンドポイントを指定する場合は、見本のプロバイダ設定に従い、キーの値を `agentflow/.env` または環境変数に置く。
4. 旧 `[limits.<workflow>]` の `timeout_seconds` をコンポーネントの `limits.timeout_seconds` に、`max_turns` と `max_budget_usd` を `limits.claude` に移す。コンポーネントは `minimal_agent` の `agent`、`todo_runner` の `worker`、`todo_detail_runner` の `plan`・`execute`・`split`。`max_iterations` と `max_stagnant` は `[workflows.<workflow>]` に置く。
5. 各ワークフローの手順に沿って `agentflow <workflow>` を実行する。新しい実行ログは `<project_root>/.agentflow/logs/agent.jsonl` に書かれる（[設定とログの場所](#設定とログの場所)）。

### 旧 Cline CLI の設定を移行する

1. [`config.example.toml`](config.example.toml) を `agentflow/config.toml` にコピーする。既に作成済みの場合はそのファイルを編集する。他の作業ツリー（Windows を含む）にある旧 CLI のローカル `config.toml` と `.env` は Git の管理外なので、必要な値をその作業ツリーで移す。
2. 旧 `[models.<alias>]` の `id`・`provider`・任意の `note` を移し、各エイリアスに `core = "cline"` を追加する。単発問い合わせだけの既定モデルにする場合は `[workflows.minimal_agent.components.agent]` の `model` に旧 `[models]` の `default` を指定する。
3. 対応する `[providers.<name>]` に旧設定の `api_key_env` と、旧 `provider` と同じ値の `provider_id` を指定する。API キーは `agentflow/.env` または環境変数に置く。
4. 旧 `[limits]` の `timeout_seconds` を使うコンポーネントの `limits.timeout_seconds` に移す。単発問い合わせでは `[workflows.minimal_agent.components.agent]` の `limits.cline` に、旧 `main_max_iterations` を `max_iterations` として、`max_total_tokens` と任意の `max_cost_usd` を同名で移す。旧検索の `explorer_max_iterations` と `answerer_max_iterations` に対応する設定はない。
5. アンブレラのルートで `pnpm install` を実行し、`agentflow minimal_agent --model <alias>` で確認する。

## テスト

アンブレラのルートで:

```sh
uv run pytest workflow/agentflow
pnpm --filter agentflow-cline-bridge test   # cline のブリッジ（Node）
```

単体テストは実 API を呼ばない。設定のテストは一時ディレクトリの TOML と、`Registry(cores={...})` に渡した `FakeCore` で行う。
