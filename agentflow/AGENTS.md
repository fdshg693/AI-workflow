# agentflow/ — AI エージェント非依存のワークフローのコア

Claude / Codex / Cursor / Copilot（SDK・CLI）/ Cline / Antigravity CLI（`agy`）を同じ形で呼び、反復・記録・検証・コミットを組み立てるためのライブラリ。コマンドもワークフローも持たない。使う側は [`agentflow-workflows`](../agentflow-workflows/AGENTS.md)（`todo_runner`・`auto_refactor` など）。セットアップ・コアごとの準備・使い方は `agentflow-workflows` を見る。

## 決まり

- コアは使う側を知らない。import しない、探さない、起動しない。[`test_layering.py`](src/agentflow/test_layering.py) が、逆向きの import と `[project.scripts]`・entry points の追加を止める
- 使う側が渡すもの: 設定の形（`load_config(workflows=)`）、反復の中身（`run_loop()` に渡す `LoopHooks` と、`RunRecorder` の引数。[`common/`](src/agentflow/common/AGENTS.md#反復で使う側が渡すもの)）、自分のフォルダ（`paths.use_app_dir()`。そこの `config.toml` / `.env` も探すとき）、起動に使った argv（記録用）
- コアは何を反復しているかを知らない。`todo.json` などのファイル名やワークフロー名をコードに書かない（同じテストが止める。テストの例に使うのはよい）
- パッケージの中の向きは `common/ ← cores/`

## どこに何があるか

| 知りたいこと・触るもの                                                         | 読むもの                                                                             |
| ------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------ |
| コアの一覧・確認の状態・契約・足し方。権限・保護・上限・認証は各コアのフォルダ | [`cores/`](src/agentflow/cores/AGENTS.md)                                            |
| 共通層のファイル、設定・`.env`・ログの解決順                                   | [`common/`](src/agentflow/common/AGENTS.md)                                          |
| 実行記録のファイル                                                             | [`common/docs/run-records.md`](src/agentflow/common/docs/run-records.md)             |
| `--commit` / `--verify` の仕様                                                 | [`common/docs/commit-and-verify.md`](src/agentflow/common/docs/commit-and-verify.md) |
| 起動者への質問（`LoopOptions.ask`）と承認                                      | [`common/docs/ask.md`](src/agentflow/common/docs/ask.md)                             |

`src/agentflow/` 直下の [`core_views.py`](src/agentflow/core_views.py) は、記録のうちコアごとに違う部分の読み方。

新しい仕様は、それを実装するフォルダの AGENTS.md（長いものはその `docs/`）に書き、ここには案内だけを足す。

## テスト

アンブレラのルートで（単体テストは実 API を呼ばない）:

```sh
uv run pytest workflow/agentflow
uv run --isolated --package agentflow --with pytest pytest workflow/agentflow   # コアだけを入れた環境で確かめる
pnpm --filter agentflow-cline-bridge test   # cline のブリッジ（Node）
```
