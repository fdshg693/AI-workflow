# cores/claude — Claude Agent SDK のコア

Claude Agent SDK を包み、`CORE` を公開する。コア共通の約束・確認の状態・実 API での確かめ方は [`cores/`](../AGENTS.md)。

## ファイル

- `core.py` — 本体（設定の検証と `run()`。SDK は `run()` 内で遅延 import）
- `shell_guard.py` — `access = "full"` のシェルで拒否するコマンドの判定
- `test_claude_core.py`・`test_shell_guard.py` — SDK をスタブした単体テストと、コマンドの判定のテスト
- `__init__.py` — `CORE` の再公開

## 挙動

- `access` ごとに `tools=` でモデルに見せるツールを列挙する（read-only: Read/Glob/Grep、workspace-write: ＋Write/Edit）。Bash は見せない。`permission_mode = acceptEdits`、`setting_sources = []`（設定では変えない）。`full` だけは別で、[下の節](#full普段の-claude-code-と同じ道具と設定)
- アカウントに繋いだ claude.ai のコネクタ（Gmail・Calendar・Docs）は、子プロセスの `env` に `ENABLE_CLAUDEAI_MCP_SERVERS=false` を渡して常に外す（利用者の環境変数より優先。設定では変えない）。`setting_sources = []` では外れず、無人のエージェントに見せる必要が無いうえ、ツールの定義だけで 1 回の費用が倍になる
- `protected_paths` は 2 段で事前に拒否する。PreToolUse フック（`file_path` / `path` / `notebook_path` と、Grep・Glob の `glob` / `pattern`）と、`disallowed_tools` の `Read(./todo.json)` / `Edit(./todo.json)`。後者はディレクトリ全体への Grep からも保護ファイルを外す。フックは、同じ名前の別のファイルも止める（どこにでもある `.gitignore` だけは、同じパスのときだけ）。Grep の `pattern`（正規表現）、`!` で始まる除外の glob、名前を絞らない `dir/**` は止めない。さらに共通層の事後検査が重なる
- `writable_paths`（`run_agent()` の引数。既定は制限なし）を渡すと、その外への Write / Edit を PreToolUse フックで拒否する。読み取りは制限しない。リンクと `..` は解決してから比べ、名前だけの一致では判定しない。対応するコアは今は claude だけ（`capabilities.write_scope`）で、ほかのコアに渡すと `ValueError`
- `readable_paths` を渡すと、その外の Read / Glob / Grep（と編集）を PreToolUse フックで拒否する。パスを省いた検索は作業ディレクトリの読み取りとみなし、`..` を含む glob は拒否する。対応するコアは今は claude だけ（`capabilities.read_scope`）で、ほかのコアに渡すと `ValueError`。拒否するのはツールの呼び出しだけなので、信用できない文字列はプロンプトに入れず、範囲の中のファイルとして渡す（`@パス` の展開は対象外で、未確認）
- `max_buffer_size` を 32MB にしている。SDK の既定（1MB）では、約 390KB を超える画像を Read しただけで `CLIJSONDecodeError` になる。CLI が画像を base64 で 1 行に 2 回入れるため（2026-12-26 に実測）
- 質問ツール（`request.ask`）を渡すと、`mcp_servers` にサーバーを足し、`allowed_tools` にそのツールだけを足す（無いと許可が無いとして拒否される）。`timeout` を質問の期限より長くする（既定は 30 分）。35 分待った後も入力はキャッシュから読まれ、費用は増えなかった（実 API、2026-12-28）。`--ask` の通し（`claude-sonnet-5-6`、同日）: `todo_runner` は質問 1 件に答えて 3 反復で完了、`todo_detail_runner` は plan の質問 1 件が時間切れになり、`fallback` で進んで 4 反復で完了。どちらも後の反復で聞き直さなかった
- `answer_schema` は `output_format` に渡す。Claude Code が形を確かめ、合わなければ同じセッションで聞き直す。それでも合わない（`error_max_structured_output_retries`）ときは、作業は終わっているので `status` は `success` のまま、`answer_error` に理由を入れる。`access` によらず使える（`read-only` と `full` を実 API で確認、2026-12-28）
- `ResultMessage.subtype` が `error_max_turns` / `error_max_budget_usd` なら `limit_exceeded`、`success` かつ `is_error = false` だけ `success`、ほかは `failed`
- SDK はエラーの `ResultMessage` のあとに `ResultError` を投げる。結果を受け取っていれば例外を捨てて `AgentResult` を返す（費用と終了理由が残る）。受け取る前の例外は再送出する
- `failed` のうちサービス側の理由は `AgentResult.error_kind` に入る（`agent.jsonl` と `result.json` にも残る）。HTTP 429 か `RateLimitEvent` の `rejected` は `usage_limit`（解ける時刻が分かれば `retry_at`）、5xx は `overloaded`、401 は `auth`。待つ・やり直す判断は呼び出し側がする（todo 系の 2 つは `--wait` を付けたときだけ待ってやり直し、付けなければ `failed` として止まる。`minimal_agent` は待たない。`auto_refactor` は常に待つ）。ローカルの模擬 API で見た値（2026-12-23）で、本物の利用上限では未確認
- ログの `extra` に旧版の `init_model` / `canonicalModel` / `subtype` / `is_error` と、`stop_reason` / `sdk_duration_ms` / `permission_denials` を残す。`usage` はトークン数と `total_tokens`
- モデル: SDK は同梱の Claude Code（`claude_agent_sdk/_bundled/claude --version`）を使い、PATH の `claude` は使わない。エイリアス（`sonnet` など）の解決先はその版で決まり、古い版では退役した ID になるので、設定には完全な ID を書く。0.2.201 同梱の 2.1.354 で `claude-sonnet-5-6`・`claude-opus-5-6` を確認（2026-12-22）
- 認証: `provider` を付けないエイリアスは環境変数の `ANTHROPIC_API_KEY`（`.env` は 使う側が起動時に読み込む。既存の環境変数を優先）を使い、無ければ SDK が claude CLI のログインに頼る。`[providers.<p>]` を付けると `api_key_env` の環境変数が必須になる

## `full`（普段の Claude Code と同じ道具と設定）

**このマシンの利用者の権限を、そのままエージェントに渡す**。使ってよい場面は [コーディング規約の 4](../../../../../docs/coding-conventions.md#4-権限は最小にする)。

- ツール: 読み書きと検索、`NotebookEdit`、`Bash`、`Skill`、`Agent`、`WebFetch`、`WebSearch`。`AskUserQuestion` は渡さない（質問は agentflow の質問ツールに一本化する）。`permission_mode = dontAsk` で、許可していないものは確認待ちにならず拒否される
- 設定: `setting_sources = ["user", "project", "local"]`。スキル、`CLAUDE.md`、フック、`permissions` の規則を読む。システムプロンプトは Claude Code の既定の文に、渡されたものを足す
  - `settings.json`（フックなど）が読まれるのは、作業先の直下の `.claude/` と `~/.claude/` だけ。親フォルダのものは読まれない（`CLAUDE.md` とスキルは親からも読まれる）
  - `options.claude.effort` を書かないと、利用者の設定の `effortLevel` が効く。費用に響くので、使うコンポーネントでは明示する
  - 自動メモリ（`~/.claude/projects/<作業先>/memory/`）も普段どおり読み書きする
  - MCP サーバーは質問ツールだけ（`strict_mcp_config`）。許可リストに無く使えないので、利用者の設定のものは読み込まない。claude.ai のコネクタも外れる
- 禁止コマンド: `git push`、`--no-verify`（`git commit -n` を含む）、`gh` の書き込み、呼び出し側が渡した `denied_commands` を、PreToolUse フックで拒否する。サブエージェントのシェルにも効く。コマンドを区切りと語に分けて判定するので、`echo 'git push'` やコミットメッセージの中の文字列は止まらない。`gh` は読み取りと分かるものだけを通す
- 守れないこと
  - 禁止コマンドのフックは、うっかりを防ぐもので、安全の境界ではない。スクリプトに包めば通る
  - `protected_paths` は、ファイルのツールからは事前に拒否するが、シェルからは事前に止められず、共通層の事後検査で元に戻すだけ。ほかの権限と違い、名前だけが同じ別のファイル（ルートの `.gitignore` など）や、広い glob の検索は止めない
  - 読み書きの範囲は限れない（`writable_paths` か `readable_paths` を一緒に渡すと `ValueError`）
- 通知のフック（`Stop` など）も、呼び出しのたびに動く。agentflow の側では消さない。`disableAllHooks` では、必要なプロジェクトのフックまで消えるため。フックの側で、環境変数 `CLAUDE_CODE_ENTRYPOINT`（SDK からの起動では `sdk-` で始まる）を見て分ける

実 API で確かめたこと（2026-12-28、`claude-haiku-5-5`、SDK 0.2.201、4 回で約 $0.04）: 利用者とプロジェクトのスキルと `CLAUDE.md` が見える。プロジェクトの PreToolUse フックが書き込みを拒否する。作業先の外のファイルを編集できる。質問ツールの答えを受け取って続ける。サブエージェントが動き、その `git push` も拒否される。`WebSearch` と、サブエージェント経由の `WebFetch` が使える。`--no-verify` は拒否され、普通のコミットは通る。どれも `answer_schema` と一緒に動いた。

## 変更するとき

- 挙動を変えたら「挙動」の節と[コア一覧](../AGENTS.md)の状態を更新する
- 設定キー（`limits.claude` / `options.claude` など）を変えたら `agentflow-workflows/config.example.toml` のコメントも更新する
- SDK は extra `claude` で入る（アンブレラのルートで `uv sync --package <使う側のパッケージ> --extra claude`）

## テスト

アンブレラのルートで `uv run pytest workflow/agentflow/src/agentflow/cores/claude`（実 API は呼ばない）。
