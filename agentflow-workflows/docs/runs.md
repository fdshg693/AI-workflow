# 実行記録の読み方（`agentflow-workflows runs`）

記録のファイルは、コアの[実行記録](../../agentflow/src/agentflow/common/docs/run-records.md)。

`agent.jsonl` や実行ディレクトリを直接 grep せず、`agentflow-workflows runs`（[`runs.py`](../src/agentflow_workflows/runs.py)。コアごとに違う読み方は [`core_views.py`](../../agentflow/src/agentflow/core_views.py)。CLI を入れていなければアンブレラの venv で `uv run agentflow-workflows runs` か `uv run python -m agentflow_workflows.runs`）で読む:

```sh
agentflow-workflows runs list [--limit N] [--workflow todo_runner]      # 新しい順。run_id・開始時刻・反復数・stop_reason・合計コスト・目標
agentflow-workflows runs show <run_id|前方一致|末尾の16進>              # meta の要約と反復ごとの表（コンポーネント・モデル・outcome・新しく done になった数・使用量・コスト・session_id・コミット・検証）・最後の NEXT.md
agentflow-workflows runs show <run_id> --iteration N [--events] [--prompt]  # state の差分（before→agent→after）・結果・最後の応答・イベント・渡したプロンプト
```

- どのコマンドも `--json` で切り詰めなしの機械向け出力、`--log-dir`（ワークフローと同じ解決順）か `--log-file` で別の `agent.jsonl`（とその親の `runs/`。worktree 側の agentflow のログなど）を読める
- セッションの全文は読み込まず、`show` の末尾に開き方を出す。claude・agy・codex は `uv run --project <アンブレラ> agent-logs show claude:<session_id>`（agy は `antigravity:`、codex は先頭に `AGENT_LOGS_CODEX_DIR=<専用 home>` を付けて `codex:`）。copilot_cli は専用 home の `session-state/<session_id>/events.jsonl`、cline は `<ログディレクトリ>/cline_home/<session_id>.jsonl` のパスを出す。未対応のコアは `--iteration N --events` を見る
- `meta.json` の Git の `common_dir` が残っていれば、`git log --all --grep` でトレーラ `Run-Id: <run_id>`（反復ごとのコミット）と `Dogfood-Run: <run_id>`（取り込んだコミット）を探して出す
- `meta.json` の `configured_models` と、反復で実際に使ったエイリアスが違えば、表の前に「注意: components.<c>.model=<設定> だが、反復 NN は <使ったもの> で実行された」と出す（タスクの `model` が設定より優先されるため。`--json` では `model_mismatches`）
- 表の DONE は、その反復の `before/` と `after/` の `todo.json` を比べて新しく done になった数（`+N`。`after/todo.json` が無い・壊れている回は `-`）。2 以上の反復があれば表の下に「警告: 反復 NN で N 件まとめて done」と出す（止めはしない）。`--json` では反復ごとの `newly_done`（タスク名のリスト、数えられない回は null）
- 表の USED は、そのコアの上限が数えている単位での使用量と上限（agy は `24/80 steps`、codex は `21/120 items`、cline は `38/40 iterations`、copilot_cli・copilot・cursor は `21/80 turns`）。`result.json` に `limits` の無い古い記録は値だけ、値が無ければ `-`。claude は `21 turns` と値だけ出す。`num_turns` は並列のツール呼び出しも数えるので、`max_turns` を超えても上限の超過ではない
- 実行中・中断した実行の「合計」と `list` の COST は、終わった反復の記録から足した値（`meta.json` の合計は、終わるまで書かれない）
- トークンは「新規の入力・キャッシュの読み取り・出力」に分けて、冒頭の「合計」と `--iteration` に出す（`--iteration` では `max_total_tokens` も並べる）。claude の新規の入力はキャッシュの書き込みを含む。cursor・copilot（入力にキャッシュの読み取りを含むかが未確認）と、`usage` のキーが欠けた記録は合計だけで、そういう反復が混じる実行の「合計」も合計だけにする。内訳が分かるコアの合計は内訳の和なので、キャッシュの読み取りを合計に含めていなかった 0.2.30 以前の agy の記録では、`--json` の `total_tokens` より大きい
- ツールの失敗があれば、表の下に「ツールの失敗: 反復 02 で 7 件（replace_in_file 7）」と出す。`--iteration` では 0 件も出す。copilot_cli は件数だけ。失敗を記録しないコア（claude・codex・cursor・copilot）と `timeout` の回は「記録なし」
- やり直しを待っている実行（`--wait`）は、`list` の STOP に「待機中（〜12-28 05:00）」（端末の時刻）、`show` の冒頭に「待機中: 利用上限のため … まで待ち、同じ反復をやり直す」と出す。予定の時刻を過ぎても終わりの記録が無ければ、`list` はほかの実行と同じ「実行中/中断」に戻る。`--json` では `waiting` に記録のまま入る
- 答えを待つ質問がある実行（[`--ask`](asks.md)）は、`list` の STOP に「質問待ち」、`show` の冒頭に質問の番号を出す。質問の置き場と、実行が生きている印（ファイルロック）から決めるので、強制終了した実行には出さない。`list --json` では `open_questions`（番号のリスト）。[承認の依頼](asks.md#承認の依頼に答える)を待つ実行は「承認待ち」で、`open_approvals` に入る
- `--ask` の付いた実行では、`show` の冒頭に「質問: 4 件（答え 2・任せる 1・時間切れ 1）」と出す。`--iteration` では、その反復の質問と答えを全文で出す（`--json` ではどちらも `asks`）
- やり直した反復があれば、表の下に「やり直し: 反復 02 で 2 回（利用上限 1・過負荷 1、費用 $0.7500）」と、やり直す前の呼び出しの理由と費用を出す。表の行は最後の呼び出しだけで、冒頭の「合計」とトークンには全部の呼び出しが入る。`--iteration` では 1 回ずつの結果・待った秒数・全文の開き方を出し、`show` の「セッションの全文」にもやり直す前の分を並べる（`--json` では `retries`・`retry_transcripts`）
- 表の VERIFY は `pass` / `fail` に要約を括弧で添える。失敗なら `verify.json` の `commands` から、失敗したコマンドと終わり方（`make lint — 終了コード 2`・タイムアウト・起動できません）。成功なら `tail` の最後の空でない行（前後の `=` を除く。pytest なら `185 passed, 1 skipped in 3.2s`）。`commands` の無い古い記録は失敗でも `tail` の最後の行
- `stop_reason` が `all_done` で、最後に検証した反復の検証が失敗していれば、表の下に「警告: 最後の検証（反復 NN）が失敗したまま全タスクが完了しました」と出す
- `after/` を持つ最後の反復の `after/NEXT.md` が空でなければ、`show` の末尾に「最後の NEXT.md」として先頭 20 行を出す（`--json` では `final_next` に全文）。エージェントが最後のタスクの後に書いた引継ぎで、最終報告として書かせたものではない
- `--iteration` は、エージェントの最後の応答を「最後の応答」として全文出す（`final` イベント。無い回と古い記録では出さない）
- `--events` は記録したイベントを 1 件 1 行で出す。ツール呼び出しには、入力の要約があれば添える（`[tool] Read {"file_path": "a.py"}`）。ツールの結果は `[tool_result] Read: <結果>`、失敗なら `[tool_result] Read（失敗）: <結果>` と出す（空なら `（空）`。500 文字までに縮めてある）
- 表の OUTCOME が `stop: <reason>` の回は、`prepare` が止めたか、承認の答えが無く、エージェントを呼ばずに止まった回（`stop.json`）。`none` の回は `result.json` も `stop.json` も無い回（コアが例外を投げた、またはこの機能より前の記録で `prepare` が止めた回）
