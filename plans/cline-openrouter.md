---
type: Plan
status: ready
steps: # 上から実行順
  verify-openrouter: todo # 実 API で、動くことと費用の値を確かめる（課金あり）
  update-examples-and-docs: todo # 設定例・文書・スキルを OpenRouter に替える
  wrap-up: todo
---

# cline コアのプロバイダを OpenRouter に替える 実装プラン

ClinePass は **2027-01-15 に終わる**。cline コアは OpenRouter で残す（2026-12-28 ユーザー決定）。全体の順序は、アンブレラの `plans/clinepass-end.md` にある。

## やること

- **verify-openrouter**: `provider_id = "openrouter"` で cline コアを動かし、成功・費用・費用の上限を確かめる。
- **update-examples-and-docs**: 設定例・`.env.example`・文書・`agentflow-cli` スキルから、ClinePass の案内を無くす。

コアのコードは変えない見込み。固定している SDK（`@cline/agents` 0.2.0）は `openrouter` を組み込みで持つ。確かめた結果、費用が正しく出ないときだけ、下の「費用」の決定に従ってブリッジを直す。

着手の条件: なし。使う OpenRouter の ID は、すでに `registry/models.yaml` にあるので、検査で警告も出ない。

## 読むべきファイル・実行推奨Grep

**確かめ方を決めるため（優先度: 高）**

- 読む: `agentflow/src/agentflow/cores/cline/AGENTS.md` — 「挙動」の費用と認証、「実 API での確認」
- 読む: `agentflow/src/agentflow/cores/AGENTS.md` — 実 API での確かめ方のコマンド
- 読む: `agentflow/src/agentflow/cores/cline/bridge/lib/runner.mjs` — `usage-updated` での打ち切りと、`cost` の作り方

**替える場所を確かめるため（優先度: 高）**

- Grep: `cline-pass|ClinePass|CLINE_API_KEY`（リポジトリ全体。`node_modules/`・`logs/` を除く）

**費用の値の出どころを疑うため（優先度: 中）**

- Grep: `cline-free/`（`@cline/llms` の `dist/index.js`） — 費用は、プロバイダの報告額、無ければ SDK の単価表から計算する

## 触るファイル

### 変更

- `agentflow-workflows/config.example.toml` — cline のモデル例、`[providers.*]` の例、上限のコメント
- `agentflow-workflows/src/agentflow_workflows/test_config.py` — `config.example.toml` の見出し（`cline-glm`・`cline-pass`）を文字列で探して検証している。**設定例と同じコミットで直す**
- `agentflow-workflows/.env.example` — `CLINE_API_KEY` を `OPENROUTER_API_KEY` に
- `agentflow/src/agentflow/cores/cline/AGENTS.md` — 費用・認証の説明と、確認記録の追加
- `agentflow/src/agentflow/cores/AGENTS.md` — コア一覧の確認の状態
- `agentflow-workflows/dogfood/model-comparison.md` — 比較の表は変えず、ClinePass が終わったことを 1 行足す
- `_plugin/workflow-tools/skills/agentflow-cli/SKILL.md` — 費用の上限と `$0.0000` の説明（`meta.version` も上げる）。`$0.0000` が無料を意味しないという注意は、ClinePass に限らない説明にして残す

### 変更しない

- `test_cline_core.py`・`test-*.mjs` の `cline-pass`。プロバイダ名は任意の文字列として扱っており、テストの意味は変わらない
- `agentflow-workflows/config.toml`（gitignore した端末の設定）。`minimax` のエイリアスが ClinePass を使っているので、書き換えるかをユーザーに聞く

## 決定事項・注意点／落とし穴

| 決定                                                                                         | 理由                                                                                               |
| -------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------- |
| 設定例のモデルは `moonshotai/kimi-k3.1-pro`（`role = "daily"`）にする                        | `registry/models.yaml` の daily の採用モデル。確認が失敗したら `role` を書かない                   |
| 設定例の cline の上限に `max_cost_usd` を入れる                                              | 定額から従量に変わる。トークンの上限だけでは金額が読めない                                         |
| `z-ai/glm-5.3` と `deepseek/deepseek-v4.1-flash-1214` は `minimal_agent` で 1 回ずつ確かめる | glm は入口が変わっても動くかだけを見る。deepseek は SDK の単価表に無く、`skills/` が軽量用に勧める |
| `call_cost_cap()` は今のまま返さない                                                         | 金額が分からないときに止まらない。実行全体の費用の上限に使えるのは、必ず止まるコアだけ             |
| 定額枠の代わりを、OpenRouter の無料モデル（`:free`）で用意しない                             | 1 日の回数に上限があり、1 反復で何十回も呼ぶ使い方に合わない                                       |

- **費用**: SDK の単価表は古い。2026-12-28 の時点で、`kimi-k3.1-pro` は表が入力 $2・出力 $10、OpenRouter の実際は $0.3・$8（100 万トークンあたり）。`deepseek-v4.1-flash-1214` は表に無い。プロバイダの報告額が届いていれば問題ない。
  - 確かめ方: 同じ実行の `cost_usd` を、OpenRouter の Activity（または generation API）の額と比べる。
  - 表の単価で計算されていたら、`max_cost_usd` は早めに止まる側にずれる。設定例と `AGENTS.md` にそう書く。
  - **額が分からないとき、`cost_usd` は空ではなく 0 になる**（SDK が未報告の額を 0 として足す）。「トークンを使ったのに 0」なら、そのモデルでは `max_cost_usd` が効かない。ブリッジは直さず、`AGENTS.md` に書き、トークンの上限を必須のままにする。
- **費用の上限の確認**は、`max_cost_usd` をごく小さく（$0.0001 など）して `limit_exceeded` になるかを見る。
- 見込みの費用は、全部で $1 未満。始める前にユーザーに伝える。キーは `OPENROUTER_API_KEY` を `agentflow-workflows/.env` に置く（今あるのは `tools/skill-tools/.env` だけ。勝手に写さず、ユーザーに頼む）。
- `kimi-k3.1-pro` は `minimal_agent` と `todo_runner` で 1 回ずつ確かめる。作業先は一時フォルダにする。
- SDK の版は上げない。上げるのは月次の更新に任せる（`registry/versions.yaml` に cline の依存の例外がある）。

## ルール更新ポイント

- `agentflow/src/agentflow/cores/cline/AGENTS.md`: 「費用」の行を、OpenRouter での実際の動きに書き換える。

## 進め方

- **実行主体**: メインエージェント。`verify-openrouter` は、キーと課金の了承を得てから始める。

## 報告事項

- [ ] 端末の `agentflow-workflows/config.toml` の `minimax` は、2027-01-15 から動かなくなる（プラン作成時）

## 完了記録
