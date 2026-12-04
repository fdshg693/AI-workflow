# cores/cline — Cline SDK のコア（Node ブリッジ経由）

Cline SDK は Node 専用なので、Python のコアが Node のブリッジを子プロセスとして起動し、stdin/stdout の JSON Lines でやり取りする。挙動（ツール・保護・上限・認証）は [`../../AGENTS.md` の cores/cline](../../../../AGENTS.md#corescline)、コア共通の約束は [`../AGENTS.md`](../AGENTS.md)。

## ファイル

- `core.py` — `ClineCore`。設定の検証と `run()`（ブリッジの起動 → `run` 要求 → 結果の正規化 → 終了）
- `bridge_client.py` — 子プロセスの起動・JSON Lines の送受信・回収（今は単発起動だけ。常駐に切り替えるときもこれを使う）
- `bridge/` — Node のパッケージ `agentflow-cline-bridge`（アンブレラの `pnpm-workspace.yaml` に登録）。`@cline/agents@0.2.0` と `zod` を固定
  - `bridge.mjs` — プロトコルの読み書きと要求の振り分け
  - `lib/runner.mjs` — `Agent` を 1 回実行する（購読・上限での abort・終了理由の判別）。
  - `lib/tools.mjs` — ファイルツール（`read_file` / `list_files` / `grep_search`、書き込み可なら `write_file` / `replace_in_file`）。
  - `test-*.mjs` — Node の単体テスト（`node --test`）
- `test_cline_core.py` — Python で書いた偽ブリッジを起動する単体テスト（Node も SDK も使わない）
- `bench_startup.py` — ブリッジの起動オーバーヘッドの計測（A: 起動→`ready`、B: 初回実行の上乗せ。`--with-mock` は API 不要、`--with-api --alias <a>` は課金あり）。SDK の版や Node を上げたときに回し、結果が `../../AGENTS.md` の値から大きく変わったら単発起動のままでよいか見直す

## プロトコル

1 行 1 メッセージの JSON。stdout はプロトコル専用で、ブリッジは `console.*` を stderr に向ける（stderr は親の stderr にそのまま流れる）。

| 向き    | type       | 中身                                                                                                                                                                                                                 |
| ------- | ---------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 子 → 親 | `ready`    | 起動直後に 1 回。`sdkVersion` / `startupMs`（Node の起動から SDK の import までの ms）/ `pid`                                                                                                                        |
| 子 → 親 | `event`    | `id` / `kind`（`session` = 開始時の `sessionId`、`text` = assistant のメッセージ、`tool` = ツール名、`tool_error` = 失敗メッセージ、`notice` = `status-notice`）/ `text`                                             |
| 子 → 親 | `result`   | `id` / `reason`（`completed` / `max_iterations` / `max_total_tokens` / `max_cost_usd` / `aborted` / `failed`）/ `sdkStatus` / `error` / `iterations` / `usage` / `cost` / `text` / `agentId` / `runId` / `sessionId` |
| 子 → 親 | `error`    | `id`（壊れた行・未知の type には `null`）/ `message`。ブリッジは落ちずに次の行を読む                                                                                                                                 |
| 親 → 子 | `run`      | `id` / `prompt` / `systemPrompt` / `workdir` / `access` / `providerId` / `modelId` / `apiKey` / `baseUrl` / `limits`（`maxIterations` / `maxTotalTokens` / `maxCostUsd`）/ `protectedPaths` / `sessionLogDir`        |
| 親 → 子 | `abort`    | `id`。`run-started` より前でも覚えておき、`run-started` で改めて abort する（SDK はその前の abort を無視する）                                                                                                       |
| 親 → 子 | `shutdown` | 実行中の run を abort し、最大 5 秒待って終わる。stdin が閉じたときも同じ                                                                                                                                            |

- `id` は親が付ける。同じブリッジで複数の `run` を並べられる（常駐モード向け）。同じ `id` の重複は `error`
- API キーは `run` の中だけで渡す（argv・子の環境変数には載せない）
- `sessionLogDir/<sessionId>.jsonl` に prompt・完成した発話・提供された思考デルタ・ツールの入力と結果を追記する。要求全体や snapshot は保存しない。終了行の `reasoningAvailable` は思考デルタの有無。中断時は終了行がない場合があり、壊れた最終行は無視する。
- `reason` → `status` の対応は Python 側（`core.py` の `status_for`）: `completed` → success、`max_*` → limit_exceeded、ほかは failed

## 変更するとき

- プロトコルを変えたら、`bridge.mjs`・`core.py`・この表・両方のテスト（`test-bridge.mjs` と `test_cline_core.py` の偽ブリッジ）を揃える
- ツールを変えたら `test-tools.mjs` と、`core.py` の `tool_guidance` を揃える
- SDK の版を上げるときは `test-runner.mjs` の「本物の Agent」のテスト（偽のモデルで maxIterations・abort・ツールのエラー結果を確かめる）が通ることを見る
- 挙動を変えたら `../../AGENTS.md` の cores/cline 節、設定キーを変えたら `../../config.example.toml` のコメントも更新する

## テスト

アンブレラのルートで:

```sh
pnpm --filter agentflow-cline-bridge test   # ツール・ランナー・プロトコル（API は呼ばない）
uv run pytest workflow/agentflow/src/agentflow/cores/cline
```

依存は `pnpm install`（アンブレラのルート）で入る。`bridge/node_modules` が無いと、`run()` は `pnpm install` を案内する RuntimeError になる。
