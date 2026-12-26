# 実行記録

反復するワークフロー（`todo_runner` / `todo_detail_runner`）は、起動ごとに `run_id`（`YYYYMMDDTHHMMSSZ-<workflow>-<4 桁の 16 進>`、UTC）を振り、起動時と終了時に 1 行で表示する。`agent.jsonl` の各行には `run_id` / `iteration` / `workdir` が入る（`minimal_agent` では `run_id` は null）。

実行ディレクトリは `log_file` の親の `runs/<run_id>/`（既定 `<project_root>/.agentflow/logs/runs/`。[設定とログの場所](../AGENTS.md#設定とログの場所)）。

全完了は反復の後（コミットの後・停滞判定の前）に `run_loop` の `finished` で判定する。上限の回に最後のタスクを終えても `all_done`・exit 0 で終わり、確かめるだけの反復ディレクトリは作らない。`stop.json` が書かれるのは、起動時点で全完了しているときと、todo_detail_runner の `prepare` が中断を返したときだけ。

`max_iterations` で止まったときは、`todo.json` の残りのタスク数と「`todo.json` を残したまま同じ目標・同じ `--workdir` で起動し直すと続きから始まる」ことを表示する。起動し直したとき `--max-iterations` は残りの分でよい。

未完了の `todo.json` がある状態で起動すると、同じログディレクトリの記録から、ワークフローと workdir の実パスが一致し `stop_reason` が `all_done` 以外の最新の実行を探し、`meta.json` の `resumed_from` に残す（起動時に `続き: <run_id>` と出し、`runs show` の冒頭にも出す）。見つからなければ null。

## ファイル

- `meta.json` — 起動単位の情報
  - 入力: 目標・argv・workdir・`config.toml` のパスと SHA-256（中身は写さない）・`log_dir`・上限・開始時の Git の `head` / `branch` / `common_dir`（workdir が Git 管理下のときだけ）
  - モデル: 使ったコンポーネントのエイリアスとコア。`configured_models` は設定から決まるコンポーネントごとのエイリアス（todo_detail_runner だけ。`--model` で上書きした実行と todo_runner では null）
  - 続き: `resumed_from`（続きにあたる前の `run_id`。無ければ null）
  - 結果: 開始/終了時刻・`exit_code`・`error`・`stop_reason`（`all_done` / `prepare_stopped` / `agent_failed` / `stagnant` / `max_iterations` / `commit_failed` / `cancelled` / `error`）・合計（反復数・`cost_usd`・トークン。`cost_usd` が null のコアが混じると合計も null）
- `events.jsonl` — エージェントの進捗イベント。1 行に `ts` / `iteration` / `kind` / `text`
- `iterations/NN/` — 反復ごと
  - `before/` — `prepare` の前の state ファイル（todo_runner の `NEXT.md` は `prepare` で消えるので、その前の中身が残る）
  - `agent/` — エージェントの直後の state ファイル（todo_detail_runner の `RESULT.json` は `after_run` で消えるので、ここに残る）
  - `after/` — `after_run` の後（異常終了の回は `run_agent` の後）の state ファイル
  - `prompt.md` / `system_prompt.md` — 実際に渡したプロンプト
  - `result.json` — `AgentResult` の要約（コンポーネント・エイリアス・コア・status・terminal_reason・model・session_id・num_turns・usage・cost_usd・violations・extra）。`limits` はその回に使ったコアの上限（`--max-turns` の上書き後の値。省略した任意の上限は入らない。0.2.31 以前の記録には無い）。`--fix-final-verify` の修正反復だけ `fix_final_verify: true`
  - `commit.json` — `--commit` のときだけ。`hash` / `subject` / `files_changed` / `insertions` / `deletions`。差分が無かった回は `null`
  - `verify.json` / `verify.log` — `--verify` のときだけ。`verify.json` は `ok`・`timeout_s`・`duration_s`・コマンドごとの `command` / `exit_code` / `duration_s` / `timed_out` / `error`・`tail`（失敗したコマンドの出力の末尾 60 行・4000 文字）。`verify.log` は全出力
  - `stop.json` — `prepare` がエージェントを呼ばずに止めた回だけ。`{"reason": "all_done" | "prepare_stopped"}`

ID を通知するコアでは、タイムアウト時も判明済みの `session_id` を `agent.jsonl` と `result.json` に残す。

欠けたファイルがありうる: `prepare` が 0/1 を返した回は `before/` と `stop.json` だけ、コアが例外を投げた回は `result.json` と `agent/` / `after/` が無い。古い実行ディレクトリの掃除は無い（ログディレクトリの `runs/` ごと消せばよい）。

## 記録の読み方（`agentflow runs`）

`agent.jsonl` や実行ディレクトリを直接 grep せず、`agentflow runs`（[`runs.py`](../../runs.py)。コアごとに違う読み方は [`core_views.py`](../../core_views.py)。CLI を入れていなければアンブレラの venv で `uv run agentflow runs` か `uv run python -m agentflow.runs`）で読む:

```sh
agentflow runs list [--limit N] [--workflow todo_runner]      # 新しい順。run_id・開始時刻・反復数・stop_reason・合計コスト・目標
agentflow runs show <run_id|前方一致|末尾の16進>              # meta の要約と反復ごとの表（コンポーネント・モデル・outcome・新しく done になった数・使用量・コスト・session_id・コミット・検証）・最後の NEXT.md
agentflow runs show <run_id> --iteration N [--events] [--prompt]  # state の差分（before→agent→after）・結果・イベント・渡したプロンプト
```

- どのコマンドも `--json` で切り詰めなしの機械向け出力、`--log-dir`（ワークフローと同じ解決順）か `--log-file` で別の `agent.jsonl`（とその親の `runs/`。worktree 側の agentflow のログなど）を読める
- セッションの全文は読み込まず、`show` の末尾に開き方を出す。claude・agy・codex は `uv run --project <アンブレラ> agent-logs show claude:<session_id>`（agy は `antigravity:`、codex は先頭に `AGENT_LOGS_CODEX_DIR=<専用 home>` を付けて `codex:`）。copilot_cli は専用 home の `session-state/<session_id>/events.jsonl`、cline は `<ログディレクトリ>/cline_home/<session_id>.jsonl` のパスを出す。未対応のコアは `--iteration N --events` を見る
- `meta.json` の Git の `common_dir` が残っていれば、`git log --all --grep` でトレーラ `Run-Id: <run_id>`（反復ごとのコミット）と `Dogfood-Run: <run_id>`（取り込んだコミット）を探して出す
- `meta.json` の `configured_models` と、反復で実際に使ったエイリアスが違えば、表の前に「注意: components.<c>.model=<設定> だが、反復 NN は <使ったもの> で実行された」と出す（タスクの `model` が設定より優先されるため。`--json` では `model_mismatches`）
- 表の DONE は、その反復の `before/` と `after/` の `todo.json` を比べて新しく done になった数（`+N`。`after/todo.json` が無い・壊れている回は `-`）。2 以上の反復があれば表の下に「警告: 反復 NN で N 件まとめて done」と出す（止めはしない）。`--json` では反復ごとの `newly_done`（タスク名のリスト、数えられない回は null）
- 表の USED は、そのコアの上限が数えている単位での使用量と上限（agy は `24/80 steps`、codex は `21/120 items`、cline は `38/40 iterations`、copilot_cli・copilot・cursor は `21/80 turns`）。`result.json` に `limits` の無い古い記録は値だけ、値が無ければ `-`。claude は `21 turns` と値だけ出す。`num_turns` は並列のツール呼び出しも数えるので、`max_turns` を超えても上限の超過ではない
- トークンは「新規の入力・キャッシュの読み取り・出力」に分けて、冒頭の「合計」と `--iteration` に出す（`--iteration` では `max_total_tokens` も並べる）。claude の新規の入力はキャッシュの書き込みを含む。cursor・copilot（入力にキャッシュの読み取りを含むかが未確認）と、`usage` のキーが欠けた記録は合計だけで、そういう反復が混じる実行の「合計」も合計だけにする。内訳が分かるコアの合計は内訳の和なので、キャッシュの読み取りを合計に含めていなかった 0.2.30 以前の agy の記録では、`--json` の `total_tokens` より大きい
- ツールの失敗があれば、表の下に「ツールの失敗: 反復 02 で 7 件（replace_in_file 7）」と出す。`--iteration` では 0 件も出す。copilot_cli は件数だけ。失敗を記録しないコア（claude・codex・cursor・copilot）と `timeout` の回は「記録なし」
- 表の VERIFY は `pass` / `fail` に要約を括弧で添える。失敗なら `verify.json` の `commands` から、失敗したコマンドと終わり方（`make lint — 終了コード 2`・タイムアウト・起動できません）。成功なら `tail` の最後の空でない行（前後の `=` を除く。pytest なら `185 passed, 1 skipped in 3.2s`）。`commands` の無い古い記録は失敗でも `tail` の最後の行
- `stop_reason` が `all_done` で、最後に検証した反復の検証が失敗していれば、表の下に「警告: 最後の検証（反復 NN）が失敗したまま全タスクが完了しました」と出す
- `after/` を持つ最後の反復の `after/NEXT.md` が空でなければ、`show` の末尾に「最後の NEXT.md」として先頭 20 行を出す（`--json` では `final_next` に全文）。エージェントが最後のタスクの後に書いた引継ぎで、最終報告として書かせたものではない
- 表の OUTCOME が `stop: <reason>` の回は `prepare` がエージェントを呼ばずに止めた回（`stop.json`）。`none` の回は `result.json` も `stop.json` も無い回（コアが例外を投げた、またはこの機能より前の記録で `prepare` が止めた回）
