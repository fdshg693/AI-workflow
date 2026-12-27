---
type: Plan Step
---

# Step 4: 反復ループに --wait を足す

> [02-shared-parts.md](02-shared-parts.md) の `retry.py` と、[03-loop-budget.md](03-loop-budget.md) の時間の上限を使う。

## やること

`--wait` を付けると、エージェントが失敗したとき、待ってから同じ反復の中でやり直す。

| 失敗の種類                         | 動き                                                                                        |
| ---------------------------------- | ------------------------------------------------------------------------------------------- |
| 利用上限                           | 解ける時刻の 1 分後まで待つ。時刻が分からなければ 15 分                                     |
| 過負荷                             | 30 秒から 10 分まで間隔を広げて 5 回。だめなら `agent_failed`                               |
| 理由の分からない失敗               | 30 秒待って 1 回。だめなら `agent_failed`。claude 以外のコアの `status=failed` はすべてこれ |
| 認証、1 回の上限、タイムアウト     | やり直さず `agent_failed`                                                                   |
| 待つと全体の時間の上限に達する     | 待たずに `max_minutes`                                                                      |
| やり直すと全体の費用の上限を超える | 待たずに `max_cost`                                                                         |

最後に失敗で終わるときは、今と同じく検証とコミットをしてから止まる。修正反復（`--fix-final-verify`）の途中でも、この表のとおりに終わる。

記録と表示:

- `iterations/NN/retries.jsonl`: やり直す前に失敗した回を 1 行ずつ残す。中身は `result.json` と同じ項目に、待った秒数を足したもの。`result.json` と `prompt.md` は最後の回だけ。失敗した回の `session_id` は `retries.jsonl` に残し、`runs show` の「セッションの全文」にも出す。
- `meta.json` の `waiting`: 待っている間だけ、理由と再開の予定時刻を入れる。
- `runs list` は「待機中（〜時刻）」、`runs show` は待機中の行と、反復ごとのやり直しの回数・理由・費用を出す。

## 読むべきファイル・実行推奨Grep

**やり直しを入れる場所を確かめるため（優先度: 高）**

- 読む: `agentflow/src/agentflow/common/loop.py` の `_execute`・`_call_agent`
- 読む: `agentflow/src/agentflow/common/run_record.py` の `save_call`・`save_result`・`finish` — `save_result` は合計に足すのと同時に反復も数える
- 読む: `agentflow-workflows/src/agentflow_workflows/todo_detail_runner/todo_detail_runner.py` の `prepare`・`after_run` — `RESULT.json` を消す場所

**表示を漏らさないため（優先度: 高）**

- 読む: `agentflow-workflows/src/agentflow_workflows/runs.py` の `cmd_list`・`_print_run_header`・`_print_iteration_warnings`・`show_iteration`
- 読む: `agentflow/src/agentflow/core_views.py` の `run_tokens` — `result.json` だけを足している

**眠らせない処理を移すため（優先度: 中）**

- 読む: `agentflow-workflows/src/agentflow_workflows/auto_refactor/cli.py` の `_keep_awake`

## 触るファイル

### 変更

- `agentflow/src/agentflow/common/loop.py` — `LoopOptions` に `wait`、`LoopHooks` に「やり直す前に呼ぶ処理」（省略可）、`_Loop` のやり直し
- `agentflow/src/agentflow/common/run_record.py` — `retries.jsonl` と `waiting` の読み書き
- `agentflow/src/agentflow/core_views.py` — 合計のトークンに、やり直す前の分も足す
- `agentflow-workflows/src/agentflow_workflows/command.py` — `--wait`、眠らせない処理
- `agentflow-workflows/src/agentflow_workflows/auto_refactor/cli.py` — 眠らせない処理を `command.py` のものに替える
- `agentflow-workflows/src/agentflow_workflows/auto_refactor/tests/test_combine.py` — `cli._keep_awake` を差し替えている行
- `agentflow-workflows/src/agentflow_workflows/runs.py`
- `agentflow-workflows/src/agentflow_workflows/todo_detail_runner/todo_detail_runner.py` — やり直す前に `RESULT.json` を消す
- テスト: `test_loop.py`、`test_loop_endings.py`、`test_run_record.py`、`test_core_views.py`、`test_command.py`、`test_runs.py`、`test_contract.py`、`test_todo_detail_runner.py`
- 文書: 「ルール更新ポイント」のとおり

## 決定事項・注意点／落とし穴

| 決定                                                                                                                                                               | 理由                                                                                                                                                                                                                           |
| ------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| やり直しのプロンプトの末尾に「前の呼び出しは途中で失敗した。途中の変更が残っているかもしれない。引継ぎや状態のファイルが更新されていれば、そちらを正とする」と足す | 作業フォルダは巻き戻さない。途中まで書いたファイルを、エージェントが完成したものと思い込むのを防ぐ。失敗した回が引継ぎを書き直していた場合にも、古い引継ぎに従わせない。ファイル名は共通層に書けないので、一般的な言い方にする |
| state ファイルは元に戻さない                                                                                                                                       | `todo_runner` では、タスクを `done` にした後に失敗することがある。戻すと、済んだ作業をもう一度させる                                                                                                                           |
| `todo_detail_runner` だけは、やり直す前に `RESULT.json` を消す                                                                                                     | 失敗した回の結果を、やり直した回の結果として適用しないため                                                                                                                                                                     |
| 費用とトークンは全部の回を足し、反復の数は 1 のままにする                                                                                                          | 払った額を隠さない。反復の数は `--max-iterations` と比べる値                                                                                                                                                                   |
| 待つときは、予定の時刻まで 60 秒以下に刻んで眠る                                                                                                                   | Mac が眠ると、長い sleep は起きた後まで延びる。刻めば、起きてから 1 分以内に気づく                                                                                                                                             |
| `--wait` のときは、放置で Mac が眠るのを防ぐ                                                                                                                       | `auto_refactor` と同じ。蓋を閉じた場合は防げない                                                                                                                                                                               |

- 検証とコミットは、やり直しが終わってから 1 回だけ行う。途中の失敗ごとには行わない。
- 写しの `agent/` と `after/` は、最後の回の後に 1 回だけ取る。写しは古いファイルを消さないので、失敗した回でも取ると、その回の `RESULT.json` が最後の回のものに見える。
- `after_run` に渡す違反は、最後の回の分だけにする。保護ファイルは呼び出しごとに元へ戻っているので、前の回の違反で正しい結果まで捨てない。前の回の分は `retries.jsonl` に残す。
- `todo_runner` では、失敗した回が `done` にしたタスクと、やり直した回のタスクで、1 反復に 2 件 `done` になることがある。`runs show` の「まとめて done」の警告は出るが、許容する。
- 待っている間の Ctrl+C は、今と同じ `cancelled` で終わる。`finish` で `waiting` を消す。
- 強制終了すると `waiting` が残る。予定の時刻を過ぎていて終了の記録が無ければ、`runs list` は今と同じ「実行中/中断」と出す。
- コアが例外を投げた場合（SDK が無い、claude の結果が届く前に接続が切れたなど）はやり直さない。今と同じ `error` で終わる。
- `agent.jsonl` には、同じ `run_id` と `iteration` の行がやり直しの分だけ並ぶ。
- テストは時計と sleep を差し替え、実際には待たない。差し替え口は `run_loop()` の引数にし、`LoopOptions` には入れない。

## ルール更新ポイント

- `agentflow/src/agentflow/common/AGENTS.md`: 「反復で使う側が渡すもの」の表に、やり直す前に呼ぶ処理
- `agentflow/src/agentflow/common/docs/run-records.md`: `retries.jsonl`、`waiting`、合計の数え方
- `agentflow-workflows/docs/runs.md`: 待機中とやり直しの表示
- `agentflow/src/agentflow/common/docs/commit-and-verify.md`: 修正反復の途中で上限に当たったときの終わり方
- `agentflow/src/agentflow/cores/claude/AGENTS.md`、`agentflow-workflows/src/agentflow_workflows/todo_runner/AGENTS.md`、`todo/AGENTS.md`: 「失敗したら即中断」の説明
- `agentflow-workflows/config.example.toml`: claude の上限のコメントに、`--wait` を付けると利用上限と過負荷はやり直すこと
- `_plugin/workflow-tools/skills/agentflow-cli/SKILL.md`: `--wait` を付ける場面、`agent_failed` の行、待っている実行を止まったと誤解しないこと

## 実行中に判明した変更

- `result.json` は呼び出しのたびに書き、やり直す直前に `retries.jsonl` へ移す。待っている間に強制終了しても、失敗した呼び出しの結果と費用が残る。
- 待ち終わったときにも全体の上限を見る。蓋を閉じて端末が眠ると、予定より長く待つことがあるため。
- 理由の呼び名（「利用上限」など）は画面と `runs` の両方で使うので、`common/retry.py` に置いた。待ちを省くテストのフィクスチャは `agentflow_workflows/conftest.py` に置いた。
- やり直しを見送って `max_cost`・`max_minutes` で止まったときは、`agent_failed` と同じく `NEXT.md` の引継ぎが次の起動に渡らない。文書とスキルに書いた。

## 作業単位

- [x] `retries.jsonl` と `waiting` の記録と、`runs`・`core_views` での表示
- [x] ループのやり直し、`--wait`、眠らせない処理、`RESULT.json` の片付けと、文書
- [x] スキル

確認:

- 失敗の種類の表の各行を、`FakeCore` の台本で通す。既存の `test_loop_endings.py` の期待値は変えない。
- `cli.py` を変えるコミットの前に、`auto_refactor` のテストと概要の「クローンでの検査」を通す。
- やり直した回のプロンプトに、`NEXT.md` の引継ぎが残っていること。
- 使い捨ての作業フォルダで、claude（sonnet）の `todo_runner` を `--wait` と 2 つの上限を付けて 1 回動かし、`runs show` を見る。費用は $1 以下の見込みで、実行前にユーザーに伝える。
- 本物の利用上限はわざと起こせない。次に起きたときに記録を見ることを、報告事項に残す。

## 進め方

- **実行主体**: メインエージェント。
