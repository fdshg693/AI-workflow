---
type: Plan Step
---

# Step 2: コアに質問の仕組みを入れる

## やること

`agentflow` に、質問の置き場・MCP サーバー・待っている間の時計・反復への組み込みを入れ、claude・codex のコアから使えるようにする。このステップの後は、`LoopOptions` で有効にしたときだけ質問できる（コマンドはまだ無い）。

## 読むべきファイル・実行推奨Grep

**待っている間の扱いを決めるため（優先度: 高）**

- 読む: `agentflow/src/agentflow/common/run.py` の `run_agent` — `fail_after` の期限を、待った分だけ後ろにずらす
- 読む: `agentflow/src/agentflow/common/loop.py` の `_call_agent`・`_call_until_settled`・`_over_budget` — 質問と答えをプロンプトに足す場所、全体の時間の上限
- 読む: `agentflow/src/agentflow/common/run_record.py` — 実行ディレクトリのレイアウトと `finish`

**コアへの渡し方を決めるため（優先度: 高）**

- 読む: `agentflow/src/agentflow/common/interface.py` の `AgentRequest`・`CoreCapabilities`・`EventKind`
- 読む: `agentflow/src/agentflow/cores/claude/core.py` の `build_options`、`cores/codex/core.py` の `thread_config`

**壊しやすい所を確かめるため（優先度: 中）**

- 読む: `agentflow/src/agentflow/test_layering.py` — common は cores を知らず、コマンドも持たない
- Grep: `event.kind|EventKind`（両パッケージ） — `print_event` は知らない種類で `KeyError` になる
- 読む: `agentflow/src/agentflow/common/verify.py` の `verify_guidance` — プロンプトに足す文の書き方

## 触るファイル

### 新規

- `agentflow/src/agentflow/common/ask.py` — 質問と答えの型、置き場の読み書き、生存の印、プロンプトに足す文
- `agentflow/src/agentflow/common/ask_mcp.py` — stdio の MCP サーバー（`python -m` で起動する）
- `agentflow/src/agentflow/common/test_ask.py`・`test_ask_mcp.py`
- `agentflow/src/agentflow/common/docs/ask.md`

### 変更

- `common/interface.py` — `AgentRequest` に質問ツールの起動方法、`CoreCapabilities` に対応の有無、イベントの種類に質問と答え
- `common/run.py` — 質問の監視、期限の調整、画面の表示
- `common/loop.py` — `LoopOptions` の項目、起動時の検査、プロンプトへの追加
- `common/config.py` — 省略できる `[ask]`（待つ時間と、1 回の呼び出しでの質問の数）
- `common/run_record.py` — 質問と答えのイベントの記録
- `common/fake_core.py` — 台本から質問できるようにする
- `cores/claude/core.py`・`cores/codex/core.py`
- 上のそれぞれのテスト、`common/AGENTS.md`・`common/docs/run-records.md`・`cores/AGENTS.md`・`cores/{claude,codex}/AGENTS.md`

## 決定事項・注意点／落とし穴

**質問と答えの形**

- 質問: `question`（1 文）、`context`（背景。Markdown）、`options`（0〜4 個。`label` と `description`）、`multi_select`、`fallback`（必須）。これに番号・反復・コンポーネント・時刻・期限を足して保存する。
- 答え: 選んだ選択肢、自由記述、または「任せる」（`fallback` で進めてよい）。終わり方として、時間切れと取り消しもある。
- エージェントには、時間切れも「任せる」もツールのエラーにせず、`fallback` で進めるよう伝える文を返す。

**置き場**

- `runs/<run_id>/asks/` に、質問 1 件と答え 1 件を別のファイルで置く。書きかけを読まれないよう、一時ファイルに書き終えてから置く。
- 答えは先に置いたものが勝つ。時間切れも同じ場所に答えとして書くので、遅れて来た答えは「もう締め切った」と断れる。置くときは、既にあれば失敗する方法（`os.link` など）を使う。`os.replace` は後から来たほうが上書きし、「答えた」と表示した答えを時間切れが消す。
- 実行が生きているかは、OS のファイルロックで示す。PID は使い回されるうえ、Windows では `os.kill(pid, 0)` が相手を終わらせる。
- ロックは run_id を表示する前に取り、`finish` の書き込みの後に放す。読む側は、ロックが空いていたら `meta.json` を読み直してから「異常に消えた」と判定する。
- `meta.json` は今は直接上書きしているので、別プロセスが書きかけを読みうる。一時ファイルからの置き換えに変える。
- エージェントの呼び出しが終わったら（上限・タイムアウト・Ctrl+C を含む）、残った質問を取り消しにする。書くのは `run_agent` 側。claude では、サーバーが通知を受けずに終わらされる。

**MCP サーバー**

- 標準ライブラリだけで書く。`common/` は SDK に依存しない決まりで、要るのは初期化・ツールの一覧・呼び出しだけ。起動は `sys.executable -P -m ...` にする。`-P` が無いと作業フォルダが import の先頭に入り、エージェントが書いた `json.py` などが権限の外で実行される。作業フォルダに `json.py` があっても正しく起動するテストを置く。
- 並行した呼び出しを受ける。待っている間も標準入力が閉じたら終わる。
- 標準入力の監視だけでは足りない。ワークフローが SIGKILL されると、Claude Code の CLI が生き残り、標準入力も閉じない。待っている間は実行のロックも確かめ、空いていたら「実行は終わった。何もせずに終わること」と返して終わる。質問していないときに残った CLI は、これでは止められない。`docs/ask.md` に書く。
- 期限は実時間（`time.time()`）で持ち、短い間隔で確かめる。長い `sleep` や `monotonic` で待つと、PC がスリープした分だけ遅れ、先にコア側の上限で切られる。
- 知らないメソッドには `-32601` を返す（Claude Code は `initialize` の前に `server/discover` を送る）。プロトコルの版は、相手が送ってきたものを返す。
- 1 回の呼び出しでの質問の数に上限を付ける。超えたら、質問せず自分で判断するよう返す。既定は 5 回、待つ時間は 30 分。
- 一度時間切れになったら、その実行の次の質問からは 1 分だけ待つ。答えが 1 件来たら元に戻す。そうしないと、答える人がいないときに 1 回の呼び出しで最大 150 分待つ。

**待っている間**

- 質問を見つけるのは `run_agent`。コアには「待ち」を意識させない。答えを待つ質問が 1 件以上ある間は期限を止め、無くなったら止めた分だけ延ばす。質問が重なっても二重に延ばさない。
- 時間切れを書くのは MCP サーバーだが、期限から少し過ぎても答えが無ければ `run_agent` が代わりに書き、時計を動かし直す。サーバーが落ちたときに、1 回の上限が効かなくなるのを防ぐ。サーバーを途中で止めるテストを置く。
- 監視を task group で並べると、コアの例外が `ExceptionGroup` に包まれ、`TimeoutError` の判定と記録のエラー名が変わる。元の例外のまま外へ出す。
- 全体の時間の上限（`max_total_minutes`）がある実行では、質問の期限をその残りで切る。
- 質問と答えは `--show` の値によらず画面に出す。`--show final` でも、待っていることが分からないと困る。

**反復**

- 毎回新しいセッションなので、答えは次の反復に伝わらない。その実行でのこれまでの質問と答えを、`run_loop` が毎回プロンプトの末尾に足す。`--wait` のやり直しでも、失敗した呼び出しで得た答えを足し直す。
- 使い方の案内（いつ質問するか）も `run_loop` がシステムプロンプトの末尾に足す。ランナーごとに書くと、新しいワークフローで漏れる。
- 案内の中身: 目標やファイルから分かることは聞かない。答えで成果物が変わるときだけ聞く。後の回にも効く決定は引継ぎに書く（コアは `NEXT.md` などのファイル名を書けないので、「引継ぎ」とだけ書く）。
- 既存のプロンプトには「使ってよいのはファイルの読み書きだけ」とある。質問ツールはその例外だと明記する。
- 起動者に見せるコマンドの文は `LoopOptions` に載せて受け取る。ランナーは `LoopOptions` をそのまま渡すので、直さなくて済む。
- 記録（`RunRecorder`）が要る。無しで有効にしたら、`commit` と同じく `ValueError` にする。

**コア**

- 対応しないコアに質問ツールを渡したら `ValueError`（`write_scope` と同じ扱い。黙って無しにしない）。
- claude: `allowed_tools` に、この MCP ツールだけを足す（無いと拒否される）。`timeout`（ミリ秒。実時間で進む）を質問の期限より長くする。`alwaysLoad` は無くても見えたが、既定の変化に備えて付ける。
- codex: `tool_timeout_sec` を質問の期限より長くし、このサーバーだけ `default_tools_approval_mode = "approve"` にする。`approval_mode = deny_all` は変えない。
- codex: `features.code_mode.direct_only_tool_namespaces = ["mcp__<サーバー名>"]` を必ず付ける。無いと、待っている間も 30 秒ごとにモデルが動き、`max_items` とトークンの上限を使い切る。付ければ、質問は `max_items` の 1 件と数えるだけになる。設定が渡ることをテストで固定する。

**安全**

- 質問の置き場は、作業フォルダがログディレクトリを含むとエージェントからも書ける。エージェントが自分で答えを書けてしまうので、承認の関門としては使えない。`docs/ask.md` に書く。
- 質問には、エージェントが読んだファイルの中身が入りうる。実行記録と同じ扱いにする。

**ほかのプランとの重なり**

- `agentflow-session-tags.md` も `common/run.py` のイベント処理と `common/AGENTS.md` を触る。内容は矛盾しない。後から進めるほうが、先の変更に合わせる。

## 計画との差分

- Step 1 の結果から、codex の直接呼び出しの設定、実時間の期限、ロックによる終了、取り消しを書く側を足した（[詳細](progress/01-transport-results.md)）。
- 呼び出しが終わった印（`<call_id>.closed.json`）を足した。終了と入れ違いに置かれた質問が、答えを待ったまま残るのを防ぐ。コアが取り消しを通知したときと、この入れ違いでは、サーバーが取り消しを書く。
- ロックと置き場は、質問を有効にした実行にだけ作る（無効なら記録を変えない）。
- コアの呼び出しの上限は、質問の期限より 10 分長くした。
- `--show final` では、質問と答えを標準エラーに出す（標準出力は最後の応答だけに保つ）。

## ルール更新ポイント

- `common/AGENTS.md`: ファイルの一覧に 2 つ足す。`common/docs/ask.md`: 上の形・置き場・時計の仕様の正本にする。
- `cores/AGENTS.md`「契約」: 対応するコアは、質問の期限より長く待てる設定にし、ほかのツールの権限を広げないこと。
- `common/docs/run-records.md`: `asks/` と、新しいイベントの種類。

## 作業単位

- [x] 質問の置き場（`ask.py`）と MCP サーバー（`ask_mcp.py`）。サーバーを子プロセスで起動するテストを含む
- [x] `[ask]` の読み込みと、`run_agent` の監視・期限の調整・表示・イベントの記録（`FakeCore` で確かめる）
- [x] claude・codex のコアの対応
- [x] `run_loop` への組み込み（検査・案内・これまでの質問と答え・取り消し）

## 進め方

- **実行主体**: メインエージェント。テストは待ち時間を短くし、実 API は呼ばない。
- 確かめ方: `uv run pytest workflow/agentflow` と、無効のときに `agentflow-workflows` の画面と記録が変わらないこと（`test_output.py`・`test_loop_endings.py` の期待値を変えない）。
