---
type: Rough Plan
status: promoted
---

# 待つ・止める・聞き直す処理の共通化 ラフプラン

分類: 部品整理。待っていた反復ループの分割は 2026-12-28 に済んだので、着手できる。

## 何がしたいか（ざっくり）

`auto_refactor` だけが持っている「長く無人で動かすための処理」を agentflow の共通層へ移し、`todo_runner` と、これから作るワークフローでも使えるようにする。

## 今のずれ

`agentflow-workflows/src/agentflow_workflows/auto_refactor/agents.py` にあるもの:

| 処理                                                         | `auto_refactor`          | `todo_runner`・`todo_detail_runner`      |
| ------------------------------------------------------------ | ------------------------ | ---------------------------------------- |
| 利用上限が解ける時刻まで待つ。過負荷なら間隔を空けてやり直す | ある（`call()`）         | 無い。その場で `agent_failed` で止まる   |
| 実行全体の費用と時間の上限                                   | ある（`check_limits()`） | 無い。1 回の呼び出しの上限だけ           |
| JSON で答えさせ、形が違えば理由を添えて 1 回だけ聞き直す     | ある（`ask()`）          | `RESULT.json` を読むが、聞き直しはしない |

結果の側（`AgentResult` の `error_kind`・`retry_at`・`cost_usd`）は、すでに共通の型に入っている。使う処理だけが 1 つのワークフローに閉じている。

## 案

共通層に、互いに知らない 3 つの部品を置く。

1. **待ち方**: 結果を見て「待つ秒数・やり直す・止める」を返す。時計と sleep は引数で受け取る（今の `agents.py` と同じ）。
2. **予算**: 使った額と時間を足し、次の呼び出しの上限を足しても超えないかを答える。
3. **答えの受け取り**: 最後の `json` ブロックを取り出し、検証に落ちたら聞き直す。

`auto_refactor` はこの 3 つを使う形に直す。候補の破棄（`CycleFailed`）、台帳、途中で落ちたときの費用の数え方は、`auto_refactor` に残す。反復ループには 1 と 2 を組み込み、`--max-total-cost-usd` を足す。

## 反復ループに組み込む場所

`agentflow/src/agentflow/common/loop.py` は、起動する人が選ぶものを `LoopOptions`、反復をまたぐ状態を内部クラス `_Loop` に持つ。

- **予算**: `command.py` の引数、`LoopOptions` の 1 項目、`_Loop` の「次へ進むか」の判定（`_check_progress()` の近く）。新しい終わり方なので `run_record.py` の `StopReason` にも足す。2 つのランナーの `run()` は直さない。
- **待ち方**: エージェントを呼んで記録する `_Loop._call_agent()`。今は `_execute()` が失敗を `agent_failed` にする。やり直す回の記録（`save_call` / `save_result`）をどう残すかは未定。
- 終わり方ごとの画面・終了コード・記録は `test_loop_endings.py` が固定している。新しい終わり方はここに足す。

## 一緒に片付けるか迷っているもの: 子プロセスの止め方

止め方の実装が agentflow の中に 3 つある。`common/verify.py` と copilot_cli コアは孫プロセスまで止めるが、agy コア（`_close_process()`）は直接の子だけを止め、新しいプロセスグループも作らない。

agy が孫プロセスを残すかは確かめていない。残るなら不具合なので、このプランを待たずに先に直す。残らないなら急がない。

`automation` の `runner/process.py` にも似た処理があるが、まとめない。automation は agentflow に依存しない作りで、Windows では別の仕組み（Job Object）を使っている。

## 迷っている点

- **コアによって使える情報が違う。** `error_kind` を返すのは claude だけ。`cost_usd` を返すのは claude・cline・cursor だけで、codex・copilot（SDK・CLI）・agy は返さない。費用が分からないコアで `--max-total-cost-usd` を指定されたら、黙って無制限にせず、起動時に断る方向で考えている。
- **待っている間の表示と記録。** 数時間待つこともある。実行記録に「待っている」を残さないと、止まったように見える。
- **既定で待つか。** `todo_runner` は、今はすぐ止まる。人が見ている実行では、止まるほうがよいこともある。最初は選んだときだけ待つ。
- **聞き直しを `todo_detail_runner` にも入れるか。** `RESULT.json` が不正だと、その反復は無駄になる。どのくらい起きているかを実行記録で数えてから決める。

## 進め方の注意

- `auto_refactor` のプロンプトは 1 文字も変えない。変えなければ、課金を伴う測り直しは要らない見込み。変えることになったら `auto-refactor-followups` の測り直しとまとめる。

## 次にやること

1. agy コアが孫プロセスを残すかを、偽の CLI で確かめる。
2. 3 つの部品の引数と戻り値を、`auto_refactor` とループの両方の呼び出し側を書いてみて決める。
3. 詳細プランにする（部品を作って `auto_refactor` を載せ替える → ループに組み込む）。
