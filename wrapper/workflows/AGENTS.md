# workflows/ — ワークフロー本体

1 フォルダ 1 ワークフロー。書き方の約束（`resolve_component()` → `run_agent()`、ツール名を書かないプロンプト、`protected_paths`、FakeCore でのテスト）は [`../AGENTS.md` のワークフローの書き方](../AGENTS.md#ワークフローの書き方)。

| ワークフロー                                       | 内容                                  | コンポーネント               |
| -------------------------------------------------- | ------------------------------------- | ---------------------------- |
| [minimal_agent](minimal_agent/AGENTS.md)           | 1 回だけ問い合わせる動作確認          | `agent`                      |
| [todo_runner](todo_runner/AGENTS.md)               | todo.json / NEXT.md 駆動の反復        | `worker`                     |
| [todo_detail_runner](todo_detail_runner/AGENTS.md) | detail・タスクごとの model 付きの反復 | `plan` / `execute` / `split` |

## ワークフローを足すとき

- フォルダに `_paths.py`（`wrapper/` を `sys.path` に入れる）と `conftest.py` を既存からコピーする
- `common/config.py` の `WORKFLOW_SPECS` と `../config.example.toml` の `[workflows.<name>]` を足す
- `test_contract.py` の共通テストに `run()` を登録する。反復するワークフローは `_LOOPS`、単発のワークフローは `_WORKFLOWS` に登録する
- フォルダに `AGENTS.md` と `CLAUDE.md`（`@./AGENTS.md`）を置き、この表と `../AGENTS.md` の一覧に追記する

## テスト

アンブレラのルートで `uv run pytest workflow/wrapper/workflows`。
