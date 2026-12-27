# cores/cline — Cline SDK のコア（Node ブリッジ経由）

Cline SDK は Node 専用なので、Python のコアが Node のブリッジを子プロセスとして起動し、stdin/stdout の JSON Lines でやり取りする。コア共通の約束・確認の状態・実 API での確かめ方は [`cores/`](../AGENTS.md)。

## ファイル

- `core.py` — `ClineCore`。設定の検証と `run()`（ブリッジの起動 → `run` 要求 → 結果の正規化 → 終了）
- `bridge_client.py` — 子プロセスの起動・JSON Lines の送受信・回収（今は単発起動だけ。常駐に切り替えるときもこれを使う）
- `bridge/` — Node のパッケージ `agentflow-cline-bridge`（アンブレラの `pnpm-workspace.yaml` に登録）。`@cline/agents@0.2.0` と `zod` を固定
  - `bridge.mjs` — プロトコルの読み書きと要求の振り分け
  - `lib/runner.mjs` — `Agent` を 1 回実行する（購読・上限での abort・終了理由の判別）。
  - `lib/tools.mjs` — ファイルツール（`read_file` / `list_files` / `grep_search`、書き込み可なら `write_file` / `replace_in_file`）。
  - `test-*.mjs` — Node の単体テスト（`node --test`）
- `test_cline_core.py` — Python で書いた偽ブリッジを起動する単体テスト（Node も SDK も使わない）
- `bench_startup.py` — ブリッジの起動オーバーヘッドの計測（A: 起動→`ready`、B: 初回実行の上乗せ。`--with-mock` は API 不要、`--with-api --alias <a>` は課金あり）。SDK の版や Node を上げたときに回し、結果が「挙動」の値から大きく変わったら単発起動のままでよいか見直す

## プロトコル

1 行 1 メッセージの JSON。stdout はプロトコル専用で、ブリッジは `console.*` を stderr に向ける（stderr は親の stderr にそのまま流れる）。

| 向き    | type       | 中身                                                                                                                                                                                                                                                                                                                                |
| ------- | ---------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 子 → 親 | `ready`    | 起動直後に 1 回。`sdkVersion` / `startupMs`（Node の起動から SDK の import までの ms）/ `pid`                                                                                                                                                                                                                                       |
| 子 → 親 | `event`    | `id` / `kind`（`session` = 開始時の `sessionId`、`text` = assistant のメッセージ、`tool` = ツール名。入力があれば加工せずに `input` で付ける、`tool_result` = 成功したツールの名前（取れなければ空）。結果があれば加工せずに `output` で付ける、`tool_error` = 失敗メッセージ（ツール名入り）、`notice` = `status-notice`）/ `text` |
| 子 → 親 | `result`   | `id` / `reason`（`completed` / `max_iterations` / `max_total_tokens` / `max_cost_usd` / `aborted` / `failed`）/ `sdkStatus` / `error` / `iterations` / `usage` / `cost` / `text` / `agentId` / `runId` / `sessionId`                                                                                                                |
| 子 → 親 | `error`    | `id`（壊れた行・未知の type には `null`）/ `message`。ブリッジは落ちずに次の行を読む                                                                                                                                                                                                                                                |
| 親 → 子 | `run`      | `id` / `prompt` / `systemPrompt` / `workdir` / `access` / `providerId` / `modelId` / `apiKey` / `baseUrl` / `limits`（`maxIterations` / `maxTotalTokens` / `maxCostUsd`）/ `protectedPaths` / `sessionLogDir`                                                                                                                       |
| 親 → 子 | `abort`    | `id`。`run-started` より前でも覚えておき、`run-started` で改めて abort する（SDK はその前の abort を無視する）                                                                                                                                                                                                                      |
| 親 → 子 | `shutdown` | 実行中の run を abort し、最大 5 秒待って終わる。stdin が閉じたときも同じ                                                                                                                                                                                                                                                           |

- `id` は親が付ける。同じブリッジで複数の `run` を並べられる（常駐モード向け）。同じ `id` の重複は `error`
- API キーは `run` の中だけで渡す（argv・子の環境変数には載せない）
- `sessionLogDir/<sessionId>.jsonl` に prompt・完成した発話・提供された思考デルタ・ツールの入力と結果を追記する。要求全体や snapshot は保存しない。終了行の `reasoningAvailable` は思考デルタの有無。中断時は終了行がない場合があり、壊れた最終行は無視する。
- `reason` → `status` の対応は Python 側（`core.py` の `status_for`）: `completed` → success、`max_*` → limit_exceeded、ほかは failed

## 挙動

- SDK（`@cline/agents@0.2.0`）が Node 専用なので、`run()` のたびに Node のブリッジ（`cores/cline/bridge/bridge.mjs`）を子プロセスとして起動し、stdin/stdout の JSON Lines で 1 回分の要求を送る。形式は[プロトコル](#プロトコル)。Node は `[cores.cline] node`（既定 `node`、22 以上）
- システムプロンプトの指定がない場合、簡単な質問には直接答えるよう指示する。読み取り専用の `minimal_agent` には書き込みツールを渡さない
- ツールはブリッジ内の自前ツールだけを `Agent` に渡す（read-only: `read_file` / `list_files` / `grep_search`、workspace-write: ＋`write_file` / `replace_in_file`）。シェルは無い。`toolPolicies` は渡さない（全ツール有効・自動承認で、承認待ちで止まらない）
- 作業ディレクトリの外（絶対パス・`..`・シンボリックリンク経由も `realpath` で判定）と `protected_paths` へのアクセスは、ツールのエラー結果で事前に拒否する（`protection = pre-deny`）。`list_files` / `grep_search` の結果からも保護ファイルを外す。さらに共通層の事後検査が重なる
- ツールの成功は `tool_result` で流す（自前ツールの結果は構造なので JSON になる）。失敗は `tool_result` にせず、`ツール名: エラー` の `tool` として `[tool]` の進捗に表示し、実行結果の `extra.tool_errors` にツール名とエラーメッセージを残す。事前に拒否した操作では `violations` は空のまま
- `limits.cline`: `max_iterations`（SDK の `maxIterations`）/ `max_total_tokens`（`usage-updated` の入力＋出力の累計）が必須、`max_cost_usd` は任意。トークン・費用の上限を超えたら abort して `limit_exceeded`。`maxIterations` の超過は SDK のエラーメッセージで判別して `limit_exceeded`
- 費用: SDK は未報告のコストを 0 として集計する。`cline-pass` はカタログ単価が 0 なので `cost_usd` は常に 0 で、`max_cost_usd` は効かない。上限はトークンに頼る
- `completed` → `success`、`failed`・結果が来ない・ブリッジの異常終了 → `failed`。キャンセル時は遮蔽したスコープで `abort` を送り、最大 5 秒 `result` を待ってから stdin を閉じ、終わらなければ kill する
- SDK はプロバイダの一時的なエラーをターンごとに最大 3 回リトライする（待ちは最大 1+2+4 秒）。リトライの通知は `[cline] ...` の進捗として出る
- ログ: `num_turns` は `iterations`、`model` は null（解決後のモデル ID は SDK から取れない。指定 ID は `catalog_id` に残る）。`extra` に `iterations` / `agentId` / `runId` / `sessionId` / `sdk_status` / `error` / `bridge_startup_ms` / `sdk_version` / `provider_id`
- 全文記録は `<ログディレクトリ>/cline_home/<session_id>.jsonl` に保存し、開始時に ID を通知する。ツール結果や prompt を含むため取り扱いに注意する。思考はプロバイダが提供した分だけ記録し、提供されなかった場合は終了行に `reasoningAvailable: false` を残す。`~/.cline` は使わない。
- 認証: エイリアスに `provider` が必須（無いと設定の読み込みでエラー）。`[providers.<p>]` の `provider_id`（`cline-pass` / `openai-compatible` など）・`api_key_env`（必須）・`base_url`（任意）。キーは親が環境変数（`.env` を含む）から読み、`run` 要求の中でブリッジに渡す
- 起動モードは単発起動だけ（常駐モードは作らない）。上乗せが小さいため: 起動→`ready` は p50 283 ms / p95 319 ms、初回実行の上乗せは 22 ms（2026-12-04、`bench_startup.py --with-mock --count 5`）。見直す目安は 1.5 秒

### 実 API での確認

- 2026-11-26: 3 ワークフロー（`todo_detail_runner` は plan が Claude、execute が Cline の混在）・保護・上限・中断
- 読み取り専用で作成を頼んだ `hello.txt` は生成されず、書き込みツールが使えない旨を応答した
- 2026-12-16: `cline-pass/minimax-m3` は `model not found` になり、`cline-pass/minimax-m3.1-flash` で確認した
- 2026-12-20: 別リポジトリの TypeScript / Vue のファイル分割を `todo_runner` で実行。`cline-pass/glm-5.3` と `cline-pass/minimax-m3.1-flash` は最後の検証が pass し、手直しは無かった。1 反復の最大は 38 回・850,592 トークン（minimax。`replace_in_file` の失敗が多かった）。比較は [model-comparison.md](../../../../../agentflow-workflows/dogfood/model-comparison.md)
- ツールの結果（`tool_result`）は、偽のモデルを渡した本物の `Agent` までの確認で、実 API では未確認
- Windows は未確認

## 変更するとき

- プロトコルを変えたら、`bridge.mjs`・`core.py`・この表・両方のテスト（`test-bridge.mjs` と `test_cline_core.py` の偽ブリッジ）を揃える
- ツールを変えたら `test-tools.mjs` と、`core.py` の `tool_guidance` を揃える
- SDK の版を上げるときは `test-runner.mjs` の「本物の Agent」のテスト（偽のモデルで maxIterations・abort・ツールのエラー結果を確かめる）が通ることを見る
- 挙動を変えたら「挙動」の節と[コア一覧](../AGENTS.md)の状態、設定キーを変えたら `agentflow-workflows/config.example.toml` のコメントも更新する

## テスト

アンブレラのルートで:

```sh
pnpm --filter agentflow-cline-bridge test   # ツール・ランナー・プロトコル（API は呼ばない）
uv run pytest workflow/agentflow/src/agentflow/cores/cline
```

依存は `pnpm install`（アンブレラのルート）で入る。`bridge/node_modules` が無いと、`run()` は `pnpm install` を案内する RuntimeError になる。
