---
type: Plan Step
---

# Step 1: `minimal_agent` のターンの上限を上げる

## やること

見本の設定の `minimal_agent` で、claude の `max_turns` を 1 から 5 にする。コメントアウトしてある cursor と copilot の見本も 5 にそろえる。この端末の `config.toml` も同じ値に直す。

## 読むべきファイル・実行推奨Grep

**今の値と、値を固定しているテストを確かめるため（優先度: 高）**

- 読む: `agentflow-workflows/config.example.toml` の `[workflows.minimal_agent.components.agent]`
- 読む: `agentflow-workflows/src/agentflow_workflows/test_config.py` — 見本の `(max_turns, max_budget_usd)` を `(1, 5.0)` で固定している

## 触るファイル

### 変更

- `agentflow-workflows/config.example.toml` — 3 つのコアの `max_turns` と、理由のコメント
- `agentflow-workflows/src/agentflow_workflows/test_config.py` — 期待値
- `agentflow-workflows/config.toml` — この端末の設定（gitignore 済み。コミットされない）

## 決定事項・注意点／落とし穴

| 決定                                                    | 理由                                                                       |
| ------------------------------------------------------- | -------------------------------------------------------------------------- |
| cursor と copilot も 5 にする                           | どちらもターンを数えるので、1 のままならツールを使う質問で同じように止まる |
| cline・copilot_cli・agy の見本は変えない                | 1 より大きい値が既にあり、数える単位も違う                                 |
| `max_budget_usd`（5.0）と `max_total_tokens` は変えない | 暴走を止める役目は変わらない                                               |
| ほかの端末の `config.toml` は直さず、報告事項に書く     | Git に無いので届かない。古い値でも、今までと同じ動きをするだけ             |

- cursor と copilot は実 API で未確認のコアなので、5 で足りるかは確かめていない。

## ルール更新ポイント

- なし（値の理由は `config.example.toml` のコメントに書く）

## 作業単位

- [x] 見本の設定とテスト、この端末の設定

## 進め方

- **実行主体**: メイン。
- 検証: `test_config.py`。加えて `minimal_agent` を haiku・`--show final` で 1 回流し、ファイルを 1 つ読ませる質問に答えることを見る（課金 1 回）。
