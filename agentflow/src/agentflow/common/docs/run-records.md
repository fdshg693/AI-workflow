# 実行記録

反復するワークフローは、起動ごとに `run_id`（`YYYYMMDDTHHMMSSZ-<workflow>-<4 桁の 16 進>`、UTC）を振り、起動時と終了時に 1 行で表示する。`agent.jsonl` の各行には `run_id` / `iteration` / `workdir` が入る（`minimal_agent` では `run_id` は null）。

実行ディレクトリは `log_file` の親の `runs/<run_id>/`（既定 `<project_root>/.agentflow/logs/runs/`。[設定とログの場所](../AGENTS.md#設定とログの場所)）。

全完了は反復の後（コミットの後・停滞判定の前）に `LoopHooks` の `finished` で判定する。上限の回に完了しても `all_done`・exit 0 で終わり、確かめるだけの反復ディレクトリは作らない。`stop.json` が書かれるのは、起動時点で全完了しているときと、`prepare` が中断を返したとき、[承認](ask.md#承認)の答えが期限までに無かったときだけ。

予定の区切り（`LoopHooks` の `planned_stop`）で止まると、完了ではないが正常な終わりとして `max_steps`・exit 0 になる。完了判定の後・停滞判定の前に見るので、上限の回でも `max_iterations` にならない。`stop.json` は書かない。

`max_iterations`・`max_cost`・`max_minutes`・`max_steps` と承認待ち（`awaiting_approval`）で止まったときは、使う側が `LoopHooks` の `remaining_message` で渡した文（残りの量や再開の方法）を添えて表示する。

使う側が `resume_note` を渡して（前の実行の続きから）起動すると、同じログディレクトリの記録から、ワークフローと workdir の実パスが一致し `stop_reason` が `all_done` 以外の最新の実行を探し、`meta.json` の `resumed_from` に残す（起動時に `続き: <run_id>` と出し、`runs show` の冒頭にも出す）。見つからなければ null。

## ファイル

- `meta.json` — 起動単位の情報
  - 入力: 目標・argv・workdir・`config.toml` のパスと SHA-256（中身は写さない）・`log_dir`・上限（`limits`。`max_iterations` と `max_stagnant`。`max_total_cost_usd`・`max_total_minutes` は指定したときだけ）・開始時の Git の `head` / `branch` / `common_dir`（workdir が Git 管理下のときだけ）
  - モデル: 使ったコンポーネントのエイリアスとコア。`configured_models` は設定から決まるコンポーネントごとのエイリアス（使う側が渡したときだけ。無ければ null）
  - 続き: `resumed_from`（続きにあたる前の `run_id`。無ければ null）
  - 結果: 開始/終了時刻・`exit_code`・`error`・`stop_reason`（`all_done` / `prepare_stopped` / `agent_failed` / `stagnant` / `max_iterations` / `max_cost` / `max_minutes` / `max_steps` / `commit_failed` / `awaiting_approval` / `cancelled` / `error`）・合計（反復数・`cost_usd`・トークン。`cost_usd` が null のコアが混じると合計も null）。`max_cost`・`max_minutes`（実行全体の費用・時間の上限）は反復を始める前に止めるので、その回のディレクトリは無い（`--wait` のやり直しを見送って止まったときだけは、失敗した回のディレクトリがある）。`max_cost` の判定では額が分からない回を 1 回の上限で数えるので、画面に出る「使った額」は合計と違うことがある
  - 待機: `waiting`（`{"reason", "until"}`。`--wait` でやり直しを待っている間だけある。`until` は再開の予定時刻）。待っている間に強制終了すると残るので、`until` を過ぎていれば待っているとみなさない
- `events.jsonl` — エージェントの進捗イベント。1 行に `ts` / `iteration` / `kind` / `text`。`kind` が `tool` の行には、入力があれば `input`（何に対して呼んだかの 1 行の要約。長い値を縮めて 200 文字まで。古い記録には無い）
  - `kind` が `tool_result` の行はツールの結果。`text` にツール名、`output` に結果（1 行にし、中ほどを省いて 500 文字まで。空なら空文字列）、`is_error` に失敗したか。`--show` の値によらず記録する。結果を流さないコアと古い記録には無い
  - `kind` が `final` の行は最後の応答（`AgentResult.text`）。エージェントの呼び出しごとに 1 行で、応答が空の回・例外の回・古い記録には無い。同じ文が `text` の行にもある。上限や異常で SDK の最終結果が無い回は、途中の発話の連結になるコアがある（claude・codex・cursor・agy）
  - `kind` が `question`・`answer` の行は、起動者への質問・承認の依頼とその答え（時間切れ・取り消しを含む）。`ask` に質問の番号、`answer` には `outcome`。`text` は質問の 1 文か答えで、全文は `asks/` にある
  - `output` には、エージェントが読んだファイルの一部が残る。入力の要約と結果には、コマンドに直接書かれた、またはファイルにあった秘密情報も残りうる（伏せ字にはしない。セッションの全文にも残る）
- `asks/` — エージェントからの質問と承認の依頼、その答え。質問を有効にした実行だけ（[ファイルと決まり](ask.md#置き場)）
- `iterations/NN/` — 反復ごと
  - `before/` — `prepare` の前の state ファイル（`prepare` が消すファイルも、その前の中身が残る）
  - `agent/` — エージェントの直後の state ファイル（`after_run` が消すファイルも、ここに残る）
  - `after/` — `after_run` の後（異常終了の回は `run_agent` の後）の state ファイル
  - `prompt.md` / `system_prompt.md` — 実際に渡したプロンプト
  - `result.json` — `AgentResult` の要約（コンポーネント・エイリアス・コア・status・terminal_reason・model・session_id・num_turns・usage・cost_usd・violations・extra）。`answer` は構造化した答え（`answer_schema` を渡した回だけ。ほかは `null`）、`answer_error` はそれが得られなかった理由。`limits` はその回に使ったコアの上限（`--max-turns` の上書き後の値。省略した任意の上限は入らない。0.2.31 以前の記録には無い）。`--fix-final-verify` の修正反復だけ `fix_final_verify: true`
  - `commit.json` — `--commit` のときだけ。`hash` / `subject` / `files_changed` / `insertions` / `deletions`。差分が無かった回は `null`
  - `verify.json` / `verify.log` — `--verify` のときだけ。`verify.json` は `ok`・`timeout_s`・`duration_s`・コマンドごとの `command` / `exit_code` / `duration_s` / `timed_out` / `error`・`tail`（失敗したコマンドの出力の末尾 60 行・4000 文字）。`verify.log` は全出力
  - `retries.jsonl` — `--wait` でやり直した回だけ。やり直す前に失敗した呼び出しを 1 行ずつ、`result.json` と同じ項目に `retry_reason`（`usage_limit` / `overloaded` / `unknown`）と `wait_seconds`（待った秒数）を足して残す。`result.json`・`prompt.md`・`agent/`・`after/` は最後の呼び出しの分だけ。`meta.json` の合計は、費用とトークンは全部の呼び出しを足し、反復は 1 と数える
  - `stop.json` — エージェントを呼ばずに止まった回だけ。`{"reason": "all_done" | "prepare_stopped" | "awaiting_approval"}`

ID を通知するコアでは、タイムアウト時も判明済みの `session_id` を `agent.jsonl` と `result.json` に残す。

欠けたファイルがありうる: `prepare` が 0/1 を返した回と承認待ちで終わった回は `before/` と `stop.json` だけ、コアが例外を投げた回は `result.json` と `agent/` / `after/` が無い（やり直しの前の結果は `retries.jsonl` に残る）。やり直しを待っている間に止めた回は、失敗した呼び出しの `result.json` があり、`agent/` / `after/` が無い。古い実行ディレクトリの掃除は無い（ログディレクトリの `runs/` ごと消せばよい）。

## 記録の読み方

記録を引く関数は [`run_record.py`](../run_record.py)、コアごとに違う読み方は [`core_views.py`](../../core_views.py)。表示するコマンドは使う側が持つ（[`agentflow-workflows runs`](../../../../../agentflow-workflows/docs/runs.md)）。
