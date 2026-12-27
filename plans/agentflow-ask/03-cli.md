---
type: Plan Step
---

# Step 3: `--ask` と `asks` コマンド

## やること

todo 系の 2 つのワークフローに `--ask` を足し、質問を待つ・見る・答えるための `agentflow-workflows asks` を作る。実行記録の表示にも質問を出す。

## 読むべきファイル・実行推奨Grep

**オプションの足し方を合わせるため（優先度: 高）**

- 読む: `agentflow-workflows/src/agentflow_workflows/command.py` の `add_loop_args`・`check_args`・`call_cost_cap`・`run_todo_loop` — 使いうるコアを起動時に調べて断る例は `call_cost_cap`
- 読む: `agentflow-workflows/src/agentflow_workflows/cli.py` — 予約語とサブコマンドの振り分け

**記録の引き方と表示を合わせるため（優先度: 高）**

- 読む: `agentflow-workflows/src/agentflow_workflows/runs.py` の `build_parser`・`_waiting`・`_stop_cell` — `--log-dir`・`run_id` の前方一致・待機中の表示
- 読む: `agentflow-workflows/docs/runs.md`

**テストの形を合わせるため（優先度: 中）**

- 読む: `test_contract.py`・`conftest.py` — 2 つのランナーをまとめて検証する形

## 触るファイル

### 新規

- `agentflow-workflows/src/agentflow_workflows/asks.py`・`test_asks.py`
- `agentflow-workflows/docs/asks.md`

### 変更

- `command.py`・`cli.py`・`runs.py` と、それぞれのテスト、`test_contract.py`
- `agentflow-workflows/config.example.toml` — `[ask]` の見本とコメント
- `agentflow-workflows/docs/runs.md`
- `agentflow-workflows/src/agentflow_workflows/AGENTS.md` — 予約語の一覧に `asks`、プロンプトの決まりに質問ツールの扱い

## 決定事項・注意点／落とし穴

**Step 2 でできたもの（仕様は [ask.md](../../agentflow/src/agentflow/common/docs/ask.md)）**

- `LoopOptions(ask=AskOptions(limits, start_hint, question_hint))` で有効になる。`limits` は `Config.ask`（`[ask]` の `timeout_minutes`・`max_questions`）。文の `{run_id}`・`{number}` はコアが置き換える。
- 起動時の検査は `core.capabilities.ask` を見る。置き場は `RunRecorder.asks_dir`、読み書きは `read_asks()`・`submit_answer()`・`is_running()`・`format_question()`。
- `asks/` があれば `--ask` 付きの実行。

**起動側**

- `--ask` で有効にし、`--ask-timeout-minutes` で待つ時間を上書きする（`--ask` が無ければ引数エラー）。
- 使いうるモデルのどれかが対応しないコアなら、起動せずにモデル名を挙げて止める。`todo_detail_runner` は `allowed_models` も見る。
- 起動時と質問が来たときに、打つべきコマンドを画面に出す（`--log-dir` を付けた起動なら、それも入れる）。スキルを入れていない起動者でも、出力だけで答えられるようにする。コアはコマンド名を知らないので、文は使う側から渡す。

**`asks` のサブコマンド**

| コマンド                      | すること                                                                                                 |
| ----------------------------- | -------------------------------------------------------------------------------------------------------- |
| `asks wait <run_id>`          | 答えを待つ質問が出るか、実行が終わるまで待つ。質問の全文と、そのまま使える答え方のコマンドを出して終わる |
| `asks answer <run_id> <番号>` | 答える。選択肢（番号。複数可）、自由記述（引数・ファイル・標準入力）、「任せる」のどれか                 |
| `asks list <run_id>`          | その実行の質問と答えの一覧                                                                               |
| `asks reply <run_id>`         | 人間向け。質問が来るたびに表示し、番号か文章の入力を受ける。実行が終わるまで続く                         |

- `wait` の結果は、質問あり・実行が終わった・実行が異常に消えた・時間切れ（`--timeout-seconds`）の 4 つ。先頭の行と `--json` の `status` で見分ける。終了コードは 4 つとも 0 にする。0 以外だと、Claude Code ではコマンドの失敗として通知される。`run_id` が無い、`--ask` なしの実行、などの使い方の誤りだけ 1 にする。
- `wait` は、答えていない質問が残っていればすぐに返る。答えてから次の `wait` までに来た質問を取りこぼさない。複数あれば全部出す。
- `answer` は選択肢の番号を検証し、締め切った質問・答え済みの質問は理由を出して 1 を返す。
- 長い答えや改行・引用符を含む答えのために、標準入力とファイルを受ける。
- `asks` は予約語に足す。Ctrl+C で `wait`・`reply` を止めても、実行と質問には影響しない。

**実行記録**

- `runs list` の STOP は、答えを待っている間「質問待ち」にする。質問の置き場と生存のロックから判断し（強制終了した実行を「質問待ち」と出し続けない）、`meta.json` に状態を二重に持たない。
- `runs show` は質問の数と、答え・任せる・時間切れの内訳を出す。`--iteration` ではその反復の質問と答えの全文を出す。`--json` にも入れる。

## 計画との差分

- `asks answer` の書き方は `--select`・`--text`・`--text-file <パス か ->`・`--delegate` にした。引数の書き方の誤りは argparse のまま 2（計画の「使い方の誤りは 1」は、`run_id` が無いなどの実行時の誤り）。
- 強制終了した実行に残った質問へ答えると、届かないので 1 で断る。`wait` も `question` ではなく `lost` を返す。
- `asks reply` は標準入力を別スレッドで読む。入力を待つ間の締め切りと実行の終了を、すぐに表示するため。

## ルール更新ポイント

- `agentflow-workflows/docs/asks.md`: コマンドの使い方の正本。人間と起動者のエージェントの 2 通りの流れを書く。
- `config.example.toml`: `[ask]` のキーの意味と既定値（コメントが正）。
- `src/agentflow_workflows/AGENTS.md`: 「プロンプトにツール名を書かない」は変えない。質問ツールの案内はコアが足し、「質問ツール」とだけ呼ぶ。

## 作業単位

- [x] `asks` コマンド（質問の置き場を直接作るテストで確かめる）と `docs/asks.md`
- [x] `--ask`・`--ask-timeout-minutes` と起動時の検査、画面の案内、`config.example.toml`
- [x] `runs list`・`runs show` の表示

## 進め方

- **実行主体**: メインエージェント。
- 確かめ方: `FakeCore` で質問させ、別プロセスの `asks wait` → `asks answer` で反復が進むテストを 1 本置く。`uv run --directory workflow/agentflow-workflows pytest --ignore src/agentflow_workflows/auto_refactor` を通す。`cli.py` と `command.py` を変えるので、最後に 1 回は全体も流す。
