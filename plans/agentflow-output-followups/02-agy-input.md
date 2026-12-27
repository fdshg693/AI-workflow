---
type: Plan Step
---

# Step 2: agy のツールの入力を渡す

## やること

agy の `tool` イベントに、ツールの入力（`tool_info.parameters`）を `input=` で付ける。要約は共通層が行う。あわせて、ツールの失敗の判定を公式ドキュメントの形に広げる。

## 読むべきファイル・実行推奨Grep

**項目名を確かめるため（優先度: 高）**

- 読む: [Headless mode](https://antigravity.google/docs/cli/headless.md) の「Tool calls in the stream」 — `tool_info` は `name`・`parameters`・`output`・失敗時の `error`。`state` は `ACTIVE` と `DONE` だけで、`ERROR` は載っていない。実例は `DONE` のものだけ

**通知の順序を確かめるため（優先度: 高）**

- 読む: `agentflow/src/agentflow/cores/agy/core.py` の `_notify_tool`・`_on_step_update`・`run`
- 読む: `agentflow/src/agentflow/cores/agy/test_agy_core.py` の `test_process_event_tool_emitted_once_per_step_but_error_always` と、偽プロセスの台本

## 触るファイル

### 変更

- `agentflow/src/agentflow/cores/agy/core.py`
- `agentflow/src/agentflow/cores/agy/test_agy_core.py`
- `agentflow/src/agentflow/cores/agy/AGENTS.md`

## 決定事項・注意点／落とし穴

| 決定                                                                                      | 理由                                                                                                                                           |
| ----------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------- |
| 入力が最初のイベントに載っていれば、その場で通知する                                      | 今と同じ早さで表示できる                                                                                                                       |
| 載っていなければ通知を保留し、入力が届いたとき、またはそのステップの終わりに 1 回だけ出す | 実行中（`ACTIVE`）のイベントに入力が載るかは、ドキュメントでは分からない。どちらでも入力が出るようにする                                       |
| 保留したまま止まったときは、入力なしで出す                                                | 上限・タイムアウト・異常終了の回で、最後に呼んだツールが分からなくなるのを防ぐ                                                                 |
| `state` が `ERROR` のときに加え、`DONE` でも `tool_info.error` があれば失敗として扱う     | 今は `ERROR` しか見ておらず、ドキュメントどおりに届くと失敗が通知にも `extra.tool_errors` にも出ない。実機がどちらかは未確認なので両方を受ける |
| 失敗の通知（`ツール名: エラー`）は今の形のままで、保留分をその前に出す                    | 今のテストが固定している順序を保つ                                                                                                             |

- 保留分を出す場所は、`result` イベントの前と、キャンセル・例外で抜ける経路の両方に要る。2 回出さないようにする。
- `step_index` の無いイベントは、すべて同じキー（-1）にまとまる。保留が別のツールの入力と混ざらないよう、このキーでは保留せずにすぐ出す。
- `tool_info` が無い、`parameters` が辞書でない場合も落とさない。
- 実機では確かめられない（この Mac に `agy` が無い）。確認は報告事項に残し、このステップの完了条件にはしない。

## ルール更新ポイント

- `cores/agy/AGENTS.md` の「挙動」: 入力の出どころ、保留の決まり、失敗の判定。実機では未確認であること。

## 作業単位

- [ ] `DONE` で届く失敗の判定とテスト
- [ ] 入力の受け渡しと保留、テスト、`AGENTS.md`

## 進め方

- **実行主体**: メイン。
- 検証: `cores/agy` のテスト。入力が `ACTIVE` に載る場合・`DONE` にだけ載る場合・無い場合・保留中のタイムアウトを足す。
