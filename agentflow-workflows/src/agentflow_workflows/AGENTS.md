# agentflow_workflows/ — ワークフロー本体

パッケージ全体の構成・セットアップは [`agentflow-workflows/AGENTS.md`](../../AGENTS.md)。

1 フォルダ 1 ワークフロー。[`todo/`](todo/AGENTS.md) だけはワークフローではなく、todo 系の 2 つが使う `todo.json` / `NEXT.md` の処理。

| ワークフロー                                       | 内容                                  | コンポーネント                                        |
| -------------------------------------------------- | ------------------------------------- | ----------------------------------------------------- |
| [minimal_agent](minimal_agent/AGENTS.md)           | 1 回だけ問い合わせる動作確認          | `agent`                                               |
| [todo_runner](todo_runner/AGENTS.md)               | todo.json / NEXT.md 駆動の反復        | `worker`                                              |
| [todo_detail_runner](todo_detail_runner/AGENTS.md) | detail・タスクごとの model 付きの反復 | `plan` / `execute` / `split`                          |
| [plan_runner](plan_runner/AGENTS.md)               | プランの作成・承認・実装・報告        | `propose` / `write` / `review` / `execute` / `finish` |
| [auto_refactor](auto_refactor/AGENTS.md)           | アンブレラのコードの自動リファクタ    | `scout` / `spec` / `test` / `refactor` / `review`     |

## 書き方の約束

`auto_refactor` はサブコマンドと専用の設定を持つので、`command.py`・`run_loop()`・`test_contract.py` に関わる約束は当てはまらない。決まりは [auto_refactor/AGENTS.md](auto_refactor/AGENTS.md) にある。

- コアの `run()` は直接呼ばず、`config.resolve_component(workflow, component, task_model=, cli_model=)` で決めたものを コアの `common.run.run_agent()` に渡す
- `main(argv)` は [`command.py`](command.py) の `preparse_path_args(argv)` で `--config` / `--log-dir` を先に読んでから `load_config_or_exit(paths.config, workflow=WORKFLOW)` を呼ぶ（`[workflows.<name>]` が無ければ `--help` でも終了する）。パーサは `workflow_parser(WORKFLOW, 説明)` で作り、`run()` には `log_file=paths.log_file` と `argv=recorded_argv(WORKFLOW, argv)` を渡す
- パーサには `add_show_arg(parser)` で `--show` を登録し、選ばれた表示関数 `SHOW_PRINTERS[args.show]` を `run()` の `on_event` に渡す（todo 系は `run_todo_loop()` が行う）。切り替えるのは画面だけで、記録は変えない
- 反復するワークフローは `common.loop.run_loop()` を使い、各回の準備と結果の処理だけをワークフロー側で `LoopHooks` に定義する。`run()` は反復の選択肢を `options: LoopOptions`（省略不可）で受け取り、そのまま渡す。`LoopOptions` は `run_todo_loop()` が `resolve_loop_options()` で 1 回だけ作る（設定の上限と許すブランチを通すため、ランナーでは作らない）
- プロンプトにツール名（Read / Bash など）を書かない。「作業ディレクトリ内のファイルの読み書きだけ、シェルは使わない」と中立に書き、`resolved.core.capabilities.tool_guidance` を足す（権限 `full` の役には当てはまらない。普段の道具を全部使えるので、どちらも書かない）。`--ask` の質問ツールの案内はコアの `run_loop()` が足すので、ワークフローのプロンプトには書かない（触れるときも「質問ツール」とだけ呼ぶ）
- アプリ専用のファイルは `protected_paths`（読み書きとも拒否）で渡し、戻り値の `violations` で違反を判定する。書き込みだけを一部に限るなら `writable_paths`、見せるものを絞るなら `readable_paths` を渡す（どちらも対応するコアは claude だけ）
- 権限 `full` を使うのは `plan_runner` だけ。使ってよい場面は [コーディング規約の 4](../../../docs/coding-conventions.md#4-権限は最小にする)。使うなら、質問と承認に自分で答えるコマンドを `denied_commands` で拒否する
- 反復の共通の引数は `add_loop_args()`、todo 系だけの引数（`--commit`・`--require-verify`・`--fix-final-verify`・`--ask`）は `add_todo_args()` が足す
- テストは `load_config(path, registry=Registry(modules={}, cores={...: FakeCore(...)}), workflows={...})` で作った設定で、実 API を呼ばずに行う
- 複数のワークフローで共有する振る舞い（1 回の呼び出し・反復・記録・コミット・検証）はコアの [`common/`](../../../agentflow/src/agentflow/common/AGENTS.md) に、`todo.json` / `NEXT.md` の処理は [`todo/`](todo/AGENTS.md) に実装し、`test_contract.py` にケースを足して全ワークフローで検証する。プロンプト・TODO の更新方針・detail・split・`RESULT.json` などの固有処理だけをここに置く

## ワークフローを足すとき

- フォルダに `__init__.py`（空）を置く。ワークフロー内の兄弟モジュールは相対 import（`from .constants import ...`）、外（テストを含む）からは `agentflow_workflows.<name>.<module>` で import する。`sys.path` は操作しない
- [`entries.py`](entries.py) に `WorkflowEntry`（`module:main`・1 行説明・設定の形 `WorkflowSpec`。専用の設定ファイルを読むなら `None`）の定数（名前の大文字）を足し、`WORKFLOWS` に入れる（`agentflow-workflows <name>` で起動できるようになる）。`main(argv: Sequence[str] | None = None) -> int` を公開し、`if __name__ == "__main__": raise SystemExit(main())` も残す。名前に予約語（`list` / `runs` / `asks` / `help`）は使えない。[`test_cli.py`](test_cli.py) が、全エントリが import できることと、`__init__.py` のある全フォルダ（`todo/` を除く）が一覧にあることを検査する
- [`config.example.toml`](../../config.example.toml) の `[workflows.<name>]` を足す
- `test_contract.py` の共通テストに `run()` を登録する。`todo.json` で進める反復ワークフローは `_LOOPS`、状態の持ち方が違うものは `_ALL_LOOPS`、単発のワークフローは `_WORKFLOWS` に登録する
- 反復するワークフローは `run()` で `common.run_record.RunRecorder`（目標・workdir・state ファイル名・`config.path`・`argv`・`log_file`）を作り、`run_loop(recorder=)` に渡す（[実行記録](../../../agentflow/src/agentflow/common/docs/run-records.md)）
- 標準出力を完全一致で比べる `test_output.py` では、`conftest.py` の `capture_stdout` が実行記録の行の `run_id` と実行ディレクトリを `<run_id>` / `<run_dir>` に置き換える。期待値には開始行（`実行 ID: <run_id>（記録: <run_dir>）`）と終了行を入れる
- フォルダに `AGENTS.md` と `CLAUDE.md`（`@./AGENTS.md`）を置き、この表に追記する。人間向けの [`README.md`](../../README.md) の表と [`docs/workflows.md`](../../docs/workflows.md) にも足す

## テスト

[`agentflow-workflows/AGENTS.md`](../../AGENTS.md#テスト) を見る。
