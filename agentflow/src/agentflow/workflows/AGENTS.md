# workflows/ — ワークフロー本体

1 フォルダ 1 ワークフロー。書き方の約束（`resolve_component()` → `run_agent()`、ツール名を書かないプロンプト、`protected_paths`、FakeCore でのテスト）は [`../AGENTS.md` のワークフローの書き方](../../../AGENTS.md#ワークフローの書き方)。

| ワークフロー                                       | 内容                                  | コンポーネント               |
| -------------------------------------------------- | ------------------------------------- | ---------------------------- |
| [minimal_agent](minimal_agent/AGENTS.md)           | 1 回だけ問い合わせる動作確認          | `agent`                      |
| [todo_runner](todo_runner/AGENTS.md)               | todo.json / NEXT.md 駆動の反復        | `worker`                     |
| [todo_detail_runner](todo_detail_runner/AGENTS.md) | detail・タスクごとの model 付きの反復 | `plan` / `execute` / `split` |

## ワークフローを足すとき

- フォルダに `__init__.py`（空）を置く。ワークフロー内の兄弟モジュールは相対 import（`from .constants import ...`）、外（テストを含む）からは `agentflow.workflows.<name>.<module>` で import する。`sys.path` は操作しない
- `common/config.py` の `WORKFLOW_SPECS` と `workflow/agentflow/config.example.toml` の `[workflows.<name>]` を足す
- `test_contract.py` の共通テストに `run()` を登録する。反復するワークフローは `_LOOPS`、単発のワークフローは `_WORKFLOWS` に登録する
- 反復するワークフローは `run()` で `common.run_record.RunRecorder`（目標・workdir・state ファイル名・`config.path`・`argv`・`log_file`）を作り、`run_loop(recorder=)` に渡す。`run()` は省略可能な `argv` を受け、`main()` から `sys.argv` を渡す
- 標準出力を完全一致で比べる `test_output.py` では、`workflows/conftest.py` の `capture_stdout` が実行記録の行の `run_id` と実行ディレクトリを `<run_id>` / `<run_dir>` に置き換える。期待値には開始行（`実行 ID: <run_id>（記録: <run_dir>）`）と終了行を入れる
- フォルダに `AGENTS.md` と `CLAUDE.md`（`@./AGENTS.md`）を置き、この表と `workflow/agentflow/AGENTS.md` の一覧に追記する

## テスト

アンブレラのルートで `uv run pytest workflow/agentflow/src/agentflow/workflows`。
