# minimal_agent — 一回限りのクエリによる最小動作確認

選んだモデルに 1 回だけプロンプトを送り、応答テキストと終了ステータスを表示する。読み取り専用（`access = "read-only"`）で、作業ディレクトリは CWD。セットアップは [`agentflow-workflows/AGENTS.md`](../../../AGENTS.md#セットアップ)。

## コンポーネント

| 名前    | 役割                  | 設定                                         |
| ------- | --------------------- | -------------------------------------------- |
| `agent` | プロンプトを 1 回送る | `[workflows.minimal_agent.components.agent]` |

モデルの優先順: `--model` → `components.agent.model` → `models.default`。上限は `limits.timeout_seconds` と、使うコアの `limits.<core>`（[`config.example.toml`](../../../config.example.toml)）。

## ファイル

- `minimal_agent.py` — エントリ。`common.run.run_agent()` を 1 回呼ぶ
- `test_minimal_agent.py` — FakeCore での単体テスト

## 実行

```sh
agentflow-workflows minimal_agent ["プロンプト"] [--model <エイリアス>] [--show final|tools|results]
```

既定のプロンプトは「自己紹介を1文でお願いします。」。`--show tools`（既定）は進捗を `agent:` / `[tool]`（ツール名と入力の要約）/ `result:` の行で表示し、`--show results` はそこに `[tool_result]`（ツールの結果。500 文字までの 1 行。今は claude コアだけ）の行を足し、`--show final` は最後の応答だけを見出しなしで出す。設定の行と失敗の知らせは、どれでも標準エラーに出す。`--show final` の標準出力は答えだけなので、ほかのコマンドやファイルへそのまま渡せる。

途中経過の記録（`runs`）は無い。実行結果はログディレクトリ（既定 `<project_root>/.agentflow/logs/`。[設定とログの場所](../../../../agentflow/src/agentflow/common/AGENTS.md#設定とログの場所)）の `agent.jsonl` に 1 行記録する。成功で exit 0、それ以外の status で exit 1。
