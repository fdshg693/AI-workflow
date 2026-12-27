# cores/copilot_cli — GitHub Copilot CLI のコア

手元の `copilot` コマンドを `-p` の非対話モード・`--output-format json` で子プロセスとして 1 回起動し、JSONL を読んで結果を正規化する。SDK コア（[`../copilot`](../copilot/AGENTS.md)）と違って extra は要らない。コア共通の約束・確認の状態・実 API での確かめ方は [`cores/`](../AGENTS.md)。

## ファイル

- `core.py` — 本体。設定の検証、引数・環境変数の組み立て（`build_argv` / `build_env`）、子プロセスの起動と停止、stdout の JSONL の解釈（`_RunState`）、専用 home のセッションの記録からのトークン数の読み取り（`SessionUsage`）、結果の正規化
- `test_copilot_cli_core.py` — 単体テスト。偽の CLI を子プロセスとして起動する（本物の `copilot` は起動しない）
- `testdata/fake_copilot.py` — 偽の `copilot`。`FAKE_COPILOT_SCENARIO` の台本で JSONL を出し、`$COPILOT_HOME/session-state/<id>/events.jsonl` に usage を書き、受け取った引数・環境変数を `FAKE_COPILOT_RECORD` に残す
- `testdata/read_only.jsonl` / `read_only.session.jsonl` — CLI 1.0.119 の実機の出力（stdout と、セッションの記録の `session.usage_record`）。パスを `/work` に置き換え、使わない中身を削ったもの（ツールの結果の `result.content` は、1.0.129 で確かめた形に合わせて短い中身を足した）。CLI を上げて形が変わったら取り直す
- `__init__.py` — `CORE` の再公開

## 出力の読み方（CLI 1.0.119 で確認）

- stdout は 1 行 1 イベント。逐次のイベントは `data` の下、最後の `result` はトップレベルに `sessionId` / `exitCode` / `usage`（`premiumRequests` など）
- ターンは `assistant.turn_start`、発話・モデル・出力トークンは `assistant.message`、ツールは `tool.execution_start` の `toolName`、その結果は `tool.execution_complete` の `result.content`（失敗は `error.message`。`success` が false でも `result` が付くので `error` を優先する）、CLI の版は `session.start` の `copilotVersion`
- `tool.execution_complete` にツール名は無い。並行した呼び出しは呼んだ順と違う順で終わるので、`toolCallId` で引く（1.0.129 で確認）
- 入力トークンは stdout に出ない。`session.usage_record`（`inputTokens` / `outputTokens` / `cacheReadTokens` / `cacheWriteTokens` / `reasoningTokens`）が専用 home のセッションの記録にだけ書かれるので、`assistant.message` を受けるたびに追いかけて読む
- 知らないイベント・JSON でない行は無視する（JSON でない行は `extra.non_json_lines` に数だけ残す）

## ツール名（CLI 1.0.125 で確認）

- 実際にモデルに出たツールはセッションの記録の `session.tool_baseline` で分かる
- Claude 系（`anthropic:capi:...`）: `view` / `glob` / `grep` / `create` / `edit`。GPT 系（`responses:capi:...`）: `view` / `glob` / `rg` / `apply_patch`
- `--available-tools` に並べた名前のうち、そのモデルに無いもの・存在しないものはエラーにならず黙って落ちる
- `create` の引数は `path` / `file_text` だけで、親フォルダを作れない。`apply_patch` の `*** Add File:` は親フォルダを作る。`write(<path>)` の拒否は `apply_patch` にも効く（パッチは部分適用される）
- `read(<path>)` の拒否は `grep` / `rg` の引数のパスにしか照合されず、結果に含まれるファイルは外されない。だから検索ツールは見せない

## 挙動

- SDK コア `copilot` との選び分け: extra を入れず、手で使っている CLI とその認証・バージョンで動かしたいなら `copilot_cli`。SDK のフック・権限コールバックでツール呼び出しごとに判定したいなら `copilot`
- コマンドは `[cores.copilot_cli] command`（既定 `copilot`）で変えられる
- 実行ごとに新しい uuid4 を `--session-id` に渡す（resume しない）。`-C` と子プロセスの cwd を作業ディレクトリにし、`--add-dir` / `--allow-all` / `--allow-all-paths` / `--allow-all-urls` / 共有系のフラグは使わない
- ツール: `--allow-all-tools` と `--available-tools` の組み合わせで、モデルに見せるツールを絞る（read-only: `view` / `glob`、workspace-write: ＋`create` / `edit` / `apply_patch`）。shell・Web・ask_user・サブエージェントは見せない
  - 名前はモデル系統で違うが、系統を判定せず両方を並べる（BYOK も同じ）。無い名前は黙って無視される（[ツール名](#ツール名cli-10125-で確認)）
  - 検索ツール（`grep` / `rg`）は見せない。ディレクトリ全体の検索で保護ファイル（`todo.json`・`.agentflow/.env` など）の中身が返るため。読み取りは `view` と `glob` で行う
  - フォルダを作る手段は渡さない。シェルを見せると `read` / `write` の拒否をすり抜けるため（`shell(mkdir)` の部分許可でもリダイレクトと読み取り専用コマンドが通る）。`tool_guidance` で「新しいフォルダが要るときは `apply_patch` を使うか、既存のフォルダに置く」と伝える
  - `minimal_agent` の疎通は読み取り専用なので、編集ツールが渡っているかは分からない。編集の確認は `todo_runner` で行う
- 保護: `protected_paths` を `--deny-tool` の `read(<path>)` / `write(<path>)` で事前に拒否する（`protection = pre-deny`）。作業ディレクトリ内は相対パスで書く（macOS の `/tmp` → `/private/tmp` で絶対パスが一致しないため）。さらに共通層の事後検査が重なる
- システムプロンプトは CLI に専用のフラグが無いので、共通層がプロンプトの先頭に前置する（`system_prompt = "prepend"`）
- ユーザー設定から切り離す: 専用の `COPILOT_HOME`（`<ログディレクトリ>/copilot_cli_home`）で動かし、`--no-custom-instructions` / `--disable-builtin-mcps` / `--no-auto-update` / `--sync-session=off` / `--no-ask-user` を付ける。親の環境から `COPILOT_HOME` / `COPILOT_ALLOW_ALL` / `COPILOT_MODEL` / `COPILOT_PROVIDER_*` などを外し、名前が `KEY` / `TOKEN` / `SECRET` / `PASSWORD` で終わる環境変数を `--secret-env-vars` に入れる。`--log-dir` は `<home>/agentflow-logs/<session_id>`
- `limits.copilot_cli`: `max_turns`（`assistant.turn_start` の数。ツールを 1 回呼ぶたびに 1 ターン増えるので、Claude の `max_turns` より大きめにする。`minimal_agent` でも 5〜6）/ `max_total_tokens`（入力＋出力の累計）が必須。入力トークンは stdout に出ないので、専用 home の `session-state/<id>/events.jsonl` の `session.usage_record` を `assistant.message` ごとに読み足す。超えたら子プロセスを止めて `limit_exceeded`。`--max-ai-credits`（最小 30 のソフト上限）は使わない
- 停止: キャンセル（タイムアウトを含む）・上限超過では SIGTERM を送り、5 秒で終わらなければプロセスグループごと kill する（Windows は `CREATE_NEW_PROCESS_GROUP`）。stdin は渡さない（パイプの stdin はプロンプトに足されるため）
- 結果: `result` イベントの `exitCode` が 0 なら `success`、それ以外は `failed`（`exit_code_<N>`）、`result` が来なければ `failed`（`no_result`。stderr の末尾と認証の案内を `extra` に残す）。`cost_usd` は常に null。`extra` に `cli_version` / `premium_requests` / `session_events`（CLI のネイティブの記録）/ `log_dir` / `copilot_home`
- 認証: `COPILOT_GITHUB_TOKEN` → `GH_TOKEN` → `GITHUB_TOKEN` → GitHub CLI のログイン（`gh auth login`）→ 専用 home 内の `copilot login`。ユーザーの `~/.copilot` のログインは引き継がない。BYOK はエイリアスの `provider` で `[providers.<p>]` の `type`（openai / azure / anthropic / google）・`base_url`・`api_key_env`・`wire_api`・`azure_api_version` を `COPILOT_PROVIDER_*` に渡す（BYOK の実 API は未確認）
- プロンプトはコマンドライン引数で渡すので、プロセス一覧から見える。OS の引数長の上限を超えたら文字数入りの `RuntimeError` にする

### 実 API での確認（2026-12-04、macOS・CLI 1.0.119・`claude-haiku-4.5`・GitHub CLI のログイン）

- 3 ワークフロー（`todo_detail_runner` は plan が Claude、execute が Copilot CLI の混在）とも `success`。入力トークンはセッションの記録から読めた
- 読み取り専用では `hello.txt` は作られなかった。ただしモデルが「作成した」と架空のシェル出力付きで答えることがある（結果の文面ではなくファイルで確かめる）
- `todo.json` は読み書きとも `denied`（ツールは `/private/var/...` の絶対パスを渡したが、相対の規則が効いた）。`violations` は空
- `max_turns` / `max_total_tokens` の超過はどちらも `limit_exceeded`（前者は returncode 143）。タイムアウト（8 秒）でも `copilot` のプロセスは残らなかった
- 2026-12-27（CLI 1.0.129）: ファイルを読む 1 回の標準出力を取り、コアに読ませて、ツールの結果と失敗が出ることを確認（ワークフロー経由では未確認）
- 止めた実行は `result` が来ないので `premium_requests` は null。Windows・BYOK は未確認

## 変更するとき

- 挙動を変えたら「挙動」の節と[コア一覧](../AGENTS.md)の状態を更新する
- 設定キー（`[cores.copilot_cli]` / `limits.copilot_cli`）を変えたら `agentflow-workflows/config.example.toml` のコメントも更新する
- テストで本物の `copilot` を起動しない（`command` を必ず偽の CLI か存在しない名前に向ける。起動すると API を呼んでクレジットを使う）

## テスト

アンブレラのルートで `uv run pytest workflow/agentflow/src/agentflow/cores/copilot_cli`（実 API は呼ばない）。
