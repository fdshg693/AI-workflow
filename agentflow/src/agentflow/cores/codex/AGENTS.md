# cores/codex — Codex SDK のコア

Codex SDK を包み、`CORE` を公開する。コア共通の約束・確認の状態・実 API での確かめ方は [`cores/`](../AGENTS.md)。

## ファイル

- `core.py` — 本体（設定の検証と `run()`。SDK は `run()` 内で遅延 import）
- `test_codex_core.py` — SDK をスタブした単体テスト
- `__init__.py` — `CORE` の再公開

## 挙動

- `thread_start(cwd=workdir, sandbox=read_only|workspace_write, approval_mode=deny_all, developer_instructions=system_prompt, ephemeral=False, config=...)`。`config` で `/tmp`・`$TMPDIR` への書き込みとネットワークを外し、専用 home の `config.toml` から入るフック・アプリ（MCP コネクタ）・プラグイン・画像生成・goal・ブラウザ・Web 検索を切る（Claude の `setting_sources = []` に当たる）。`multi_agent_v1__*`（サブエージェント）は切れずに残るが、同じサンドボックスの中で動く
- `approval_mode = deny_all` は必須。既定の `auto_review` はサンドボックス外への昇格（`/tmp` への書き込みなど）を自動で承認してしまう
- シェルは外せない（`can_disable_shell = false`）。`features.shell_tool = false` で `exec_command` は消えるが、読み取りツールが無くなりファイルを読めなくなる。`tool_guidance` で「読み取り専用のコマンドに限り可、作成・編集は apply_patch」と補う。書き込みはサンドボックスで作業ディレクトリに限られる
- 保護は事後検査だけ（`protection = post-check`）。`thread_start(config=)` で入れた PreToolUse フックは「未信頼」として実行されない。事後検査で戻せるのは書き換えだけで、シェルでの `todo.json` の読み取りは防げない
- 質問ツール（`request.ask`）を渡すと、`config` の `mcp_servers` にサーバーを足し、このサーバーだけ `default_tools_approval_mode = "approve"` にする（`approval_mode = deny_all` は変えない）。`features.code_mode.direct_only_tool_namespaces` も必須で、無いとモデルが待っている間も 30 秒ごとに動き、`max_items` とトークンの上限を使い切る。付ければ質問は 1 item と数えるだけ（実 API で 35 分、2026-12-28）。`--ask` の通し（`gpt-6-luna`、同日）: `todo_runner` は質問 1 件に答えて 3 反復（8〜11 items）で完了し、後の反復で聞き直さなかった
- `limits.codex`: `max_items`（`item/completed` の数）/ `max_total_tokens`（`thread/tokenUsage/updated` の `total.total_tokens`）。超えたら `interrupt()` して `limit_exceeded`。USD は取れないので `cost_usd` は常に null、`num_turns` も null（item 数は `extra.items`）
- タイムアウトは共通層が `thread_start` からターン完了までをまとめて強制する。キャンセル時は遮蔽したスコープで `interrupt()` と app-server の終了をする
- ツールの結果: `item/completed` に入力と結果が同時に入っているので、`tool` と `tool_result` を続けて流す。コマンドは標準出力と標準エラーをまとめた `aggregated_output`（終了コードが 0 以外なら先頭に `exit code N`）、ファイルの変更は差分を渡さず状態（`completed` / `failed` / `declined`）だけ。サブエージェントの呼び出し（`collabAgentToolCall`）は出力に当たる項目が無いので、結果を流さない。実 API では未確認
- `turn.status` が `completed` なら `success`、`failed` / `interrupted` は `failed`、`turn/completed` が来なければ `failed`（`no_result`）。`model` は `model/rerouted` があればその先、無ければ `thread.read()` のモデル
- 専用の `<ログディレクトリ>/codex_home` に rollout を保存し、`CODEX_HOME` と `CODEX_SQLITE_HOME` を子プロセスに指定する。`extra.codex_home` に場所を記録する。プロンプトやツール結果を含むため取り扱いに注意する
- 認証は専用 home で独立して `codex login` を行う。`provider` を付けたエイリアスは起動時にエラー

## 変更するとき

- 挙動を変えたら「挙動」の節と[コア一覧](../AGENTS.md)の状態を更新する
- 設定キー（`limits.codex` / `options.codex` など）を変えたら `agentflow-workflows/config.example.toml` のコメントも更新する
- SDK は extra `codex` で入る（アンブレラのルートで `uv sync --package <使う側のパッケージ> --extra codex`）

## テスト

アンブレラのルートで `uv run pytest workflow/agentflow/src/agentflow/cores/codex`（実 API は呼ばない）。
