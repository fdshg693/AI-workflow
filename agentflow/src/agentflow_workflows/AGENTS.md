# agentflow_workflows/ — ワークフロー本体

コア（`agentflow`）を使う側のパッケージ。依存の向きは `agentflow_workflows → agentflow` だけで、逆向きの import は [`test_layering.py`](../agentflow/test_layering.py) が止める。別のパッケージのワークフローも、同じ entry points で登録すれば `agentflow <name>` で起動できる。

1 フォルダ 1 ワークフロー。

| ワークフロー                                       | 内容                                  | コンポーネント               |
| -------------------------------------------------- | ------------------------------------- | ---------------------------- |
| [minimal_agent](minimal_agent/AGENTS.md)           | 1 回だけ問い合わせる動作確認          | `agent`                      |
| [todo_runner](todo_runner/AGENTS.md)               | todo.json / NEXT.md 駆動の反復        | `worker`                     |
| [todo_detail_runner](todo_detail_runner/AGENTS.md) | detail・タスクごとの model 付きの反復 | `plan` / `execute` / `split` |

## 書き方の約束

- コアの `run()` は直接呼ばず、`config.resolve_component(workflow, component, task_model=, cli_model=)` で決めたものを `common.run.run_agent()` に渡す
- `main(argv)` は `common.cli.preparse_path_args(argv)` で `--config` / `--log-dir` を先に読んでから `load_config_or_exit(paths.config, workflow=WORKFLOW)` を呼ぶ（`[workflows.<name>]` が無ければ `--help` でも終了する）。パーサは `common.cli.workflow_parser(WORKFLOW, 説明)` で作り、`run()` には `log_file=paths.log_file` と `argv=recorded_argv(WORKFLOW, argv)` を渡す
- 反復するワークフローは `common.loop.run_loop()` を使い、各回の準備と結果の処理だけをワークフロー側で定義する
- プロンプトにツール名（Read / Bash など）を書かない。「作業ディレクトリ内のファイルの読み書きだけ、シェルは使わない」と中立に書き、`resolved.core.capabilities.tool_guidance` を足す
- アプリ専用のファイルは `protected_paths`（読み書きとも拒否）で渡し、戻り値の `violations` で違反を判定する。書き込みだけを一部に限るなら `writable_paths` を渡す（対応するコアは claude だけ）
- テストは `load_config(path, registry=Registry(modules={}, cores={...: FakeCore(...)}), workflows={...})` で作った設定で、実 API を呼ばずに行う
- 複数のワークフローで共有する振る舞い（1 回の呼び出し・反復・記録・コミット・検証・`todo.json` / `NEXT.md` の読み取り）は [`common/`](../agentflow/common/AGENTS.md) に実装し、`test_contract.py` にケースを足して全ワークフローで検証する。プロンプト・TODO の更新方針・detail・split・`RESULT.json` などの固有処理だけをここに置く

## ワークフローを足すとき

- フォルダに `__init__.py`（空）を置く。ワークフロー内の兄弟モジュールは相対 import（`from .constants import ...`）、外（テストを含む）からは `agentflow_workflows.<name>.<module>` で import する。`sys.path` は操作しない
- [`entries.py`](entries.py) に `WorkflowEntry`（`module:main`・1 行説明・設定の形 `WorkflowSpec`）の定数（名前の大文字）を足し、`pyproject.toml` の `[project.entry-points."agentflow.workflows"]` から指して入れ直す（`agentflow <name>` で起動できるようになる）。`main(argv: Sequence[str] | None = None) -> int` を公開し、`if __name__ == "__main__": raise SystemExit(main())` も残す。名前に予約語（`list` / `runs` / `help`）は使えない。[`test_cli.py`](test_cli.py) が、全エントリが import できること・`__init__.py` のある全フォルダが登録済みであること・インストール済みの登録が `pyproject.toml` と合うことを検査する
- `workflow/agentflow/config.example.toml` の `[workflows.<name>]` を足す
- `test_contract.py` の共通テストに `run()` を登録する。反復するワークフローは `_LOOPS`、単発のワークフローは `_WORKFLOWS` に登録する
- 反復するワークフローは `run()` で `common.run_record.RunRecorder`（目標・workdir・state ファイル名・`config.path`・`argv`・`log_file`）を作り、`run_loop(recorder=)` に渡す（[実行記録](../agentflow/common/docs/run-records.md)）
- 標準出力を完全一致で比べる `test_output.py` では、`conftest.py` の `capture_stdout` が実行記録の行の `run_id` と実行ディレクトリを `<run_id>` / `<run_dir>` に置き換える。期待値には開始行（`実行 ID: <run_id>（記録: <run_dir>）`）と終了行を入れる
- フォルダに `AGENTS.md` と `CLAUDE.md`（`@./AGENTS.md`）を置き、この表に追記する

## テスト

アンブレラのルートで `uv run pytest workflow/agentflow/src/agentflow_workflows`。登録と `agentflow` コマンドから通すテストは `uv run pytest workflow/agentflow/src/agentflow_workflows`。
