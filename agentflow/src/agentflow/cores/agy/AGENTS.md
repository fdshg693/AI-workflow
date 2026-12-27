# cores/agy — Antigravity CLI（`agy`）のコア

Antigravity CLI バイナリ（`agy`）を子プロセス実行で包み、`CORE` を公開する。コア共通の約束・確認の状態・実 API での確かめ方は [`cores/`](../AGENTS.md)。

## ファイル

- `core.py` — 本体（設定の検証と `run()`。`--input-format stream-json --output-format stream-json`＋一時 `--settings` JSON で起動し、NDJSON イベントの解析・上限監視・キャンセル時の遮蔽クリーンアップを行う）
- `test_agy_core.py` — Python の偽プロセスを起動して検証する単体テスト（実 `agy` CLI は呼ばない）
- `__init__.py` — `CORE` の再公開

## 挙動

- Antigravity CLI バイナリ（`agy`、`[cores.agy] command` で差し替え可、既定 `agy`）を子プロセス実行する（追加の Python extra・pnpm 依存は不要）。`--input-format stream-json --output-format stream-json --disable-slash-commands --model <model_id> [--effort <effort>] --settings <一時 JSON>` で起動し、プロンプトは `stdin` に 1 行の JSON（`{"event":"user","message":{"content": ...}}`）として渡してすぐ閉じる（Windows のコマンドライン長・改行・先頭 `-` の問題を回避）。一時 JSON は終了時に削除する
- `--system-prompt` フラグが無いため `system_prompt = "prepend"` とし、共通層がプロンプト先頭へ付与する
- 権限・保護は一時 `--settings` JSON の `permissions.deny`（常に `Deny > Ask > Allow`）で事前に拒否する（`can_disable_shell = true`、`protection = "pre-deny"`）。常時 `command(*)`・`mcp(*)`・`read_url(*)`・`execute_url(*)` を拒否し、`read-only` では `agentMode = ""` と `write_file(*)` 拒否、`workspace-write` では `agentMode = "accept-edits"`・`toolPermission = "request-review"`・`allowNonWorkspaceAccess = false`・`enableTerminalSandbox = false`・`artifactReviewPolicy = "always-proceed"`・`disableSlashCommands = true` を設定する。`protected_paths` は `workdir` 配下なら相対 POSIX パス、外なら絶対 POSIX パスに変換し、`read_file(<path>)` と `write_file(<path>)` の両方を `deny` に入れる（`write_file(<path>)` ルールは `write_file` だけでなく `edit_file` も事前拒否することを実 CLI で確認済み）。さらに共通層の事後検査が重なる
- 制約: 既存のグローバル／ワークスペースのフック・スキル・ルールは `--settings` からは完全には遮断できない（スラッシュコマンドのみ `--disable-slash-commands` で無効化）。受信フック `agent_mailbox` だけは、子プロセスに `AGENT_MAILBOX_DISABLE=1` を渡して止める（フック側で無人実行を見分けられないため）
- `limits.agy`: `max_steps`（完了した `agent_response` / `tool` ステップ数）と `max_total_tokens`（`step_update` の累計と `result.usage` の両方で判定）が必須。上限に達したら子プロセスを終了して `limit_exceeded` を返す。合計は入力＋キャッシュの読み取り＋出力で、コアが計算する（思考は出力に含まれるので足さない）。CLI の `total_tokens` はキャッシュの読み取りを含まないので使わない。0.2.30 以前の記録の合計は CLI の値のままで、キャッシュの読み取りを含まない（その頃の上限 20 万トークンのままの `config.toml` では、正常な反復が止まりうる）。`cost_usd` は取得できないため常に null
- `options.agy`: `effort`（`low / medium / high / xhigh / max`、省略可）。ベーススラッグ専用で、`gemini-helium-low` のような effort 付きモデルスラッグと別値の `--effort` を併用すると CLI が衝突エラーになる
- 発話: 応答のステップが `DONE` になるまで溜めて、1 件で流す。途中で止まった回の溜めた分は `text` として流れない。上限や異常終了なら最後の応答には入るが、タイムアウトなどのキャンセルでは画面にも記録にも残らない
- ツールの通知: 入力は `step_update` の `tool_info.parameters` から取る。最初のイベントに入力があればその場で通知し、無ければ、入力が届くかそのステップが終わるまで保留して 1 回だけ通知する。保留したまま終わった回（上限・タイムアウト・異常終了を含む）は、入力なしで通知する。`step_index` の無いイベントは保留しない
- ツールの結果: `DONE` のとき `tool_info.output` を `tool_result` で 1 回流す（無ければ空）。失敗は `tool_result` にせず、次の項のとおり `tool` で出す
- ツールの失敗: `state` が `ERROR` のとき、または `DONE` で `tool_info.error` があるとき。`ツール名: エラー` を呼び出しの通知の後に 1 回出し、`extra.tool_errors` に残す。項目名は[公式ドキュメント](https://antigravity.google/docs/cli/headless)による。実 CLI（1.6.4）では、入力は最初の `ACTIVE` に載り、失敗は `ERROR` と `tool_info.error` の両方で届いた。保留と `DONE` の失敗は、実 CLI ではまだ起きていない
- 停止: 新しいプロセスグループで起動し、グループごと止める。正常終了では自分で終わるのを 5 秒まで待ち、上限・キャンセル（タイムアウトを含む）では SIGTERM を送って 2 秒待つ。終わらなければ SIGKILL を送る。`agy` が終わった後にも SIGKILL を送り、フックなどが残した子孫を止める（Windows で止まるのは直接の子だけ）。端末の Ctrl+C は `agy` に直接届かず、コアのキャンセルの処理が止める
- 認証: 事前の `agy auth login` または `GEMINI_API_KEY` 等の環境変数を使う。`provider` は非対応（エイリアスに付けると設定読み込み時にエラー）
- ログ・セッション: `init` から `conversation_id`（`session_id`）と `model`、`result` から `num_turns`・`usage` を記録する。反復ワークフローのセッション全文は `agentflow-workflows runs show` が出す `agent-logs show antigravity:<session_id>` で参照できる

### 実 CLI での確認

- 2026-12-04（Windows / `agy` 1.5.23、`gemini-4-hydrogen-low`）: 3 ワークフロー（`todo_detail_runner` は plan が Claude、execute が agy の混在）が完走。読み取り専用ではファイルが生成されず、`todo.json` は `read_file`・`write_file`・`edit_file` とも事前拒否（`violations` は空）。上限超過は `limit_exceeded`、タイムアウトは `timeout` で `agy.exe` は残らない。`options.agy.effort = "low"`（`gemini-4-hydrogen`）と `agent-logs show antigravity:<session_id>` も確認
- 2026-12-20（Linux、`gemini-4-hydrogen` の `low` / `medium`）: 別リポジトリの TypeScript / Vue のファイル分割を `todo_runner` で実行し、どちらも最後の検証が pass、手直し無し。1 反復の最大は 24 ステップ・213,168 トークン
- 2026-12-20（Linux / `agy` 1.6.1、`gemini-helium`）: effort 無しと `low` の `minimal_agent` が成功し、記録の `model` は `gemini-helium`。`todo_runner`（`low` / `medium`）の Python の修正と関数の整理はどちらも最後の検証に通ったが、`low` は複雑度の条件を外した。1 反復の最大は 11 ステップ・148,426 トークン。effort の既定は `high` なので `medium` を明示して使う
- 2026-12-27（macOS / `agy` 1.6.4、`gemini-helium` の `medium`）: `minimal_agent --show tools` で、ファイルの読み取りの入力（パス）と、存在しないファイルの失敗が表示された。1 ファイルを読んで答えるのに 3 ステップ（ツールの前の空の応答も数える）。`read_file` の `tool_info.output` は中身ではなく `1 lines, 40 bytes` という要約。`--show results` で、成功は `[tool_result]`、作業ディレクトリの外の読み取りの拒否は `[tool]` の行に出た
- 2026-12-28（macOS / `agy` 1.6.4、`gemini-helium` の `medium`）: 新しいプロセスグループでの起動に変えた後、`minimal_agent` が成功（終了コード 0）。`agy` は独立したグループで動き、終わった後にプロセスは残らなかった
- 比較は [model-comparison.md](../../../../../agentflow-workflows/dogfood/model-comparison.md)

## 変更するとき

- 挙動を変えたら「挙動」の節と[コア一覧](../AGENTS.md)の状態を更新する
- 設定キー（`[cores.agy]` / `limits.agy` / `options.agy`）を変えたら `agentflow-workflows/config.example.toml` のコメントも更新する
- `agy` バイナリの存在検査は `run()` の冒頭（`request.limits` 参照前）で行う（未導入でも import・設定読み込み・契約テストが通るように）

## テスト

アンブレラのルートで `uv run pytest workflow/agentflow/src/agentflow/cores/agy`（実 CLI は呼ばない）。
