---
type: Plan Step
---

# Step 2: 時間切れで先に進まない「承認」を足す

## やること

アプリからユーザーに承認を求め、答えがあるまで先に進まない仕組みを、今の質問の置き場とコマンド（`agentflow-workflows asks`）の上に足す。

今の質問ツールは承認に使えない。エージェントが聞くもので、時間切れや「任せる」なら `fallback` で進むため。

## 計画との差分

- `prepare` が返すのは `ApprovalRequest`（`question`・`context`・`on_answer`）。答えは `on_answer` で受け取り、使う側が記録してから `prepare` が呼び直される。使うには `LoopOptions.ask` が要る。
- 「やめる」の終わらせ方はコアが決めない。使う側が、次の `prepare` で 0 か 1 を返す。
- 「承認」に文章は添えられない。「承認。ただし…」の条件が落ちるため。文章だけの答えも断る。
- 終了コードは 3。待つ時間の上限は、質問と同じ `[ask] timeout_minutes`。
- 承認の文の中身（プランの場所、決定事項など）は、使う側が `context` に書く（Step 3）。

## 読むべきファイル・実行推奨Grep

**今の仕様に合わせるため（優先度: 高）**

- 読む: `agentflow/src/agentflow/common/docs/ask.md`・`ask.py` — 質問の形、置き場、実行中かどうかの判定、「限界」の節
- 読む: `agentflow-workflows/src/agentflow_workflows/asks.py` — `wait`・`answer`・`reply` の表示と、`--delegate` の扱い

**止め方を決めるため（優先度: 高）**

- 読む: `agentflow/src/agentflow/common/loop.py` — `prepare` が 0 か 1 を返す終わり方と、`max_total_minutes` の数え方
- Grep: `StopReason|stop_reason` — 終わり方を足したときに直す所（記録、`runs`、テスト）

## 触るファイル

### 変更

- `agentflow/src/agentflow/common/ask.py`・`loop.py`・`run_record.py` とそのテスト、`common/docs/ask.md`・`run-records.md`
- `agentflow-workflows/src/agentflow_workflows/asks.py`・`runs.py` とそのテスト、`docs/asks.md`・`docs/runs.md`
- `_plugin/workflow-tools/skills/agentflow-cli/SKILL.md` — `stop_reason` の表

## 決定事項・注意点／落とし穴

| 決定                                                                                                                 | 理由                                                                                                                                                     |
| -------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 承認は、エージェントの呼び出しと呼び出しの間に、アプリが出す                                                         | エージェントが自分の質問に答えて進む、といううっかりを防ぐ。シェルを持つエージェントが記録を直接書き換えることまでは防げないので、安全の境界とは書かない |
| `prepare` が「承認の依頼」を返せるようにし、`_Loop` が `await` で待つ。答えが出たら、同じ反復で `prepare` を呼び直す | `prepare` は同期関数で、イベントループの中から呼ばれる。中で待つと、Ctrl+C が効かなくなる。承認だけで反復を 1 回使うこともなくなる                       |
| 時間切れになったら、進まずに「承認待ち」で実行を終える。起動し直すと同じ承認から始まる                               | 席を外していても、費用も端末も使わない                                                                                                                   |
| 「任せる」（`--delegate`）は承認には使えない。受け付けず、選択肢で答えるよう返す                                     | 承認したことにならないため                                                                                                                               |
| 答えの形は「承認」「直す（自由記述）」「やめる」                                                                     | 直す内容を、そのまま次の `write` に渡せる                                                                                                                |
| 新しい終わり方 `awaiting_approval` を足し、終了コードは 0 でも 1 でもない値にする                                    | 完了とも失敗とも違うことを、起動した側が見分けられる                                                                                                     |

- 承認を待つ時間は、`max_total_minutes` に数えない。人の返事の遅れで、作業の時間が減るのを防ぐ。`_over_budget()` と、質問の期限を決める `run_deadline` の両方を直す。質問の待ち時間は今までどおり数える。
- `asks wait` は、承認も質問と同じく返す。起動した Claude Code が、種類を見分けて `AskUserQuestion` で聞けるようにする。
- 承認の文には、プランの場所、決定事項、依頼との差、残るリスクを入れる。起動した側が、プランを開かずに中身を伝えられるようにする。

## ルール更新ポイント

- `common/docs/ask.md`: 承認の節。「承認の関門にはならない」は、エージェントの質問だけの限界として書き直す
- `docs/asks.md`: 承認の答え方と、待たずに終わった後の再開
- `agentflow-cli` スキル: `stop_reason` の表に `awaiting_approval` を足す（`meta.version` を上げる）

## 作業単位

- [x] コア: `prepare` からの承認の依頼、終わり方 `awaiting_approval`、時間の数え方
- [x] `asks`・`runs` の表示と答え方

## 進め方

- **実行主体**: メインエージェント。
