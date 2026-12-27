# Step 1 の詳細: 質問ツールの渡し方

2026-12-28、macOS（arm64）。claude-agent-sdk 0.2.201（同梱 Claude Code 2.1.354、`haiku` = claude-haiku-5-5）、openai-codex 0.172.0（gpt-6-luna）。`ClaudeCore.build_options`・`CodexCore.thread_kwargs` を継承し、MCP の設定だけを足して呼んだ。サーバーは標準ライブラリだけの stdio で、`python -P` で起動。権限は `workspace-write`。

## 試行

| コア   | 条件                                             | 結果                                                                                            |
| ------ | ------------------------------------------------ | ----------------------------------------------------------------------------------------------- |
| claude | 5 秒。`allowed_tools` に追加、`alwaysLoad`       | 答えが届き、成果物に反映                                                                        |
| claude | `alwaysLoad` なし                                | 同じく成功（`tools=` に ToolSearch が無く、最初から見えていた）                                 |
| claude | `allowed_tools` に足さない                       | ツールは見えるが、許可が無いとして拒否                                                          |
| claude | `timeout` 40 分、35 分待ち（1 回目）             | 途中で Mac が 21 分スリープ。サーバーの待ちは止まり、実時間の 2400 秒で `timed out after 2400s` |
| claude | `timeout` 40 分、35 分待ち（`caffeinate` 付き）  | 成功。答えの後の入力もキャッシュから読んだ（$0.006）                                            |
| claude | 待っている間に取り消し                           | 約 6 秒で終了。サーバーは残らない。取り消しの通知も標準入力の終わりも、サーバーの記録に無い     |
| claude | 待っている間に本体を SIGKILL                     | CLI とサーバーが孤児で残った。10 分後に答えが返ると作業を続け、ファイルを書いてから終わった     |
| codex  | 5 秒。`default_tools_approval_mode = "approve"`  | 答えが届き、成果物に反映                                                                        |
| codex  | 承認の設定なし                                   | `MCP tool call requires approval, but approval policy is never`                                 |
| codex  | `tool_timeout_sec` 2400、2 分待ち                | 成功。ただし 30 秒ごとにモデルが動いた（次の節）                                                |
| codex  | `tool_timeout_sec` なし、90 秒待ち               | 成功。文書の「既定は 60 秒」では切れなかった                                                    |
| codex  | `tool_timeout_sec` 10、30 秒待ち                 | `timed out awaiting tools/call after 10s`。設定は効いている                                     |
| codex  | 35 分待ち、code mode のまま                      | 7 分 40 秒で `max_items`（20）に達して停止                                                      |
| codex  | 100 秒待ち、`direct_only_tool_namespaces`        | 成功。待つ間のモデルの呼び出しは 0 回                                                           |
| codex  | 100 秒待ち、`default_exec_yield_time_ms` 2400000 | 成功。同じく 0 回                                                                               |
| codex  | 35 分待ち、`direct_only_tool_namespaces`         | 成功（7 items、4.4 万トークン）。スリープを挟み、実時間では 56 分待った                         |
| codex  | 同上（`caffeinate` 付き）                        | 成功（7 items、4.4 万トークン）                                                                 |
| codex  | 待っている間に取り消し・本体を SIGKILL           | どちらもサーバーに `notifications/cancelled` が届き、プロセスは残らない                         |

サーバーは、どちらのコアでもサンドボックスの外（`agentflow-workflows/logs/`）に書けた。

## codex の code mode

手元のモデルのカタログは、全部 `tool_mode = code_mode_only`。モデルは JavaScript を実行する `exec` ツールの中から MCP のツールを呼ぶ。`exec` は 30 秒で制御をモデルに戻し、モデルは `wait` を繰り返す。1 回ごとに文脈全体（この試行で約 1.1 万トークン）を読み直し、推論の item が 1 つ増える。30 分待つと約 55 回になり、`max_items` と `max_total_tokens` のどちらも超える。

`features.code_mode.direct_only_tool_namespaces = ["mcp__agentflow_ask"]`（`mcp__<サーバー名>`）で、質問ツールだけを直接の呼び出しにできる。`default_exec_yield_time_ms` でも避けられるが、シェルの呼び出しにも効くので採らない。

## 時計

- macOS のスリープ中、Python の `time.sleep` と `time.monotonic` は止まる。Claude Code の `timeout` は実時間で進んだ。codex の `tool_timeout_sec`（2400）は、実時間 3376 秒の待ちで切れなかったので、スリープ中は進まない。
- `pmset -g log` で、05:49 に始めた試行の途中の 06:05〜06:27 がスリープだったことを確かめた。

## 費用

- claude のキャッシュは有効期間 1 時間で書かれていた（`ephemeral_1h_input_tokens`）。40 分待った後の呼び出しも 29,803 トークンをキャッシュから読み、読み直しは起きなかった。1 回 $0.006〜0.007。

## プロトコル

- Claude Code は `initialize` の前に `server/discover` を送る。`-32601` を返せば、続けて `initialize` が来る。使われた版は claude が `2025-11-25`、codex が `2025-06-18`。

## 参照

- [Claude Code の MCP](https://code.claude.com/docs/en/mcp)
- [Codex の設定](https://developers.openai.com/codex/config-reference)（`features.code_mode.direct_only_tool_namespaces`、`mcp_servers.<id>.*`）
