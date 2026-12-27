---
type: Plan Step
---

# Step 3: copilot の発話をまとめる

## やること

本文の断片（`assistant.message_delta`）を受け取るたびに `text` を流すのをやめ、応答が完成したとき（`assistant.message`）に 1 件で流す。途中で止まったときは、溜めた分を流してから終わる。

## 読むべきファイル・実行推奨Grep

**終わり方の経路を洗い出すため（優先度: 高）**

- 読む: `agentflow/src/agentflow/cores/copilot/core.py` の `_RunState`・`_send_and_observe`
- 読む: `agentflow/src/agentflow/common/run.py` の `run_agent` — タイムアウトはコアのキャンセルとして届く

**壊れるテストを知るため（優先度: 高）**

- 読む: `agentflow/src/agentflow/cores/copilot/test_copilot_core.py` の `test_session_arguments_fresh_runs_and_usage`（断片 2 件の `text` を期待している）と、上限・タイムアウトのテスト

## 触るファイル

### 変更

- `agentflow/src/agentflow/cores/copilot/core.py`
- `agentflow/src/agentflow/cores/copilot/test_copilot_core.py`
- `agentflow/src/agentflow/cores/copilot/AGENTS.md`

## 決定事項・注意点／落とし穴

| 決定                                                                | 理由                                                                                                        |
| ------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------- |
| まとめるのはコアで行い、共通層の表示では行わない                    | 記録（`events.jsonl`）も断片のままなので、画面だけ直しても足りない。ほかのコアは応答ごとに 1 件で流している |
| ストリーミングは有効のままにする                                    | 切ると断片が届かず、途中で止まった回の本文を残せない                                                        |
| 溜めた分は、`result` を流す前と、キャンセル・例外で抜けるときに流す | 上限・エラーは前者、タイムアウトと外側のキャンセルは後者を通る                                              |
| 流しても `AgentResult.text` の決め方は変えない                      | 今は溜めた断片から途中の本文を作っている。流すときに断片を消すと、上限で止まった回の `text` が空になる      |

- 後者は、中断の要求（`session.abort()`）を待つ前に行う。同じ本文を 2 回流さない。
- 完成の通知の `content` が空で断片だけがある場合も、溜めた分を流す。
- 応答が完成するまで `--show tools` の画面には何も出なくなる。ほかのコアと同じ動き。

## ルール更新ポイント

- `cores/copilot/AGENTS.md` の「挙動」: 発話は応答ごとに 1 件で流し、止まったときは途中までを流すこと。

## 作業単位

- [x] 発話をまとめる処理、テスト、`AGENTS.md`

## 進め方

- **実行主体**: メイン。
- 検証: `cores/copilot` のテスト。上限・セッションのエラー・タイムアウトのそれぞれで、途中の本文が 1 回だけ `result` の前に流れること（タイムアウトは `result` が無い）を足す。実 API では確かめない（このコアは SDK のスタブだけで確認している段階）。
