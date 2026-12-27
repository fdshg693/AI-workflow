# cores/claude — Claude Agent SDK のコア

Claude Agent SDK を包み、`CORE` を公開する。コア共通の約束・確認の状態・実 API での確かめ方は [`cores/`](../AGENTS.md)。

## ファイル

- `core.py` — 本体（設定の検証と `run()`。SDK は `run()` 内で遅延 import）
- `test_claude_core.py` — SDK をスタブした単体テスト
- `__init__.py` — `CORE` の再公開

## 挙動

- `access` ごとに `tools=` でモデルに見せるツールを列挙する（read-only: Read/Glob/Grep、workspace-write: ＋Write/Edit）。Bash は見せない。`permission_mode = acceptEdits`、`setting_sources = []`（設定では変えない）
- アカウントに繋いだ claude.ai のコネクタ（Gmail・Calendar・Docs）は、子プロセスの `env` に `ENABLE_CLAUDEAI_MCP_SERVERS=false` を渡して常に外す（利用者の環境変数より優先。設定では変えない）。`setting_sources = []` では外れず、無人のエージェントに見せる必要が無いうえ、ツールの定義だけで 1 回の費用が倍になる
- `protected_paths` は 2 段で事前に拒否する。PreToolUse フック（`file_path` / `path` / `notebook_path` と、Grep・Glob の `glob` / `pattern`）と、`disallowed_tools` の `Read(./todo.json)` / `Edit(./todo.json)`。後者はディレクトリ全体への Grep からも保護ファイルを外す。さらに共通層の事後検査が重なる
- `writable_paths`（`run_agent()` の引数。既定は制限なし）を渡すと、その外への Write / Edit を PreToolUse フックで拒否する。読み取りは制限しない。リンクと `..` は解決してから比べ、名前だけの一致では判定しない。対応するコアは今は claude だけ（`capabilities.write_scope`）で、ほかのコアに渡すと `ValueError`
- 質問ツール（`request.ask`）を渡すと、`mcp_servers` にサーバーを足し、`allowed_tools` にそのツールだけを足す（無いと許可が無いとして拒否される）。`timeout` を質問の期限より長くする（既定は 30 分）。35 分待った後も入力はキャッシュから読まれ、費用は増えなかった（実 API、2026-12-28）。`--ask` の通し（`claude-sonnet-5-6`、同日）: `todo_runner` は質問 1 件に答えて 3 反復で完了、`todo_detail_runner` は plan の質問 1 件が時間切れになり、`fallback` で進んで 4 反復で完了。どちらも後の反復で聞き直さなかった
- `ResultMessage.subtype` が `error_max_turns` / `error_max_budget_usd` なら `limit_exceeded`、`success` かつ `is_error = false` だけ `success`、ほかは `failed`
- SDK はエラーの `ResultMessage` のあとに `ResultError` を投げる。結果を受け取っていれば例外を捨てて `AgentResult` を返す（費用と終了理由が残る）。受け取る前の例外は再送出する
- `failed` のうちサービス側の理由は `AgentResult.error_kind` に入る（`agent.jsonl` と `result.json` にも残る）。HTTP 429 か `RateLimitEvent` の `rejected` は `usage_limit`（解ける時刻が分かれば `retry_at`）、5xx は `overloaded`、401 は `auth`。待つ・やり直す判断は呼び出し側がする（todo 系の 2 つは `--wait` を付けたときだけ待ってやり直し、付けなければ `failed` として止まる。`minimal_agent` は待たない。`auto_refactor` は常に待つ）。ローカルの模擬 API で見た値（2026-12-23）で、本物の利用上限では未確認
- ログの `extra` に旧版の `init_model` / `canonicalModel` / `subtype` / `is_error` と、`stop_reason` / `sdk_duration_ms` / `permission_denials` を残す。`usage` はトークン数と `total_tokens`
- モデル: SDK は同梱の Claude Code（`claude_agent_sdk/_bundled/claude --version`）を使い、PATH の `claude` は使わない。エイリアス（`sonnet` など）の解決先はその版で決まり、古い版では退役した ID になるので、設定には完全な ID を書く。0.2.201 同梱の 2.1.354 で `claude-sonnet-5-6`・`claude-opus-5-6` を確認（2026-12-22）
- 認証: `provider` を付けないエイリアスは環境変数の `ANTHROPIC_API_KEY`（`.env` は 使う側が起動時に読み込む。既存の環境変数を優先）を使い、無ければ SDK が claude CLI のログインに頼る。`[providers.<p>]` を付けると `api_key_env` の環境変数が必須になる

## 変更するとき

- 挙動を変えたら「挙動」の節と[コア一覧](../AGENTS.md)の状態を更新する
- 設定キー（`limits.claude` / `options.claude` など）を変えたら `agentflow-workflows/config.example.toml` のコメントも更新する
- SDK は extra `claude` で入る（アンブレラのルートで `uv sync --package <使う側のパッケージ> --extra claude`）

## テスト

アンブレラのルートで `uv run pytest workflow/agentflow/src/agentflow/cores/claude`（実 API は呼ばない）。
