---
type: Plan
status: implementing-in-progress
steps: # 上から実行順
  hide-in-core: done # コアで外し、テストと AGENTS.md を直す。実際の呼び出しで確かめる
  remove-workaround: paused # without_connectors と関連するテスト・規則を消す
  wrap-up: todo
---

# agentflow の claude コアでコネクタを外す 実装プラン

移動元: アンブレラの `plans/auto-refactor-found-bugs/`（`13016b1` まで）の `01-agentflow-connectors.md` を独立させたもの。見つけたときの記録は、同じ commit の `rough/01-initial-idea.md` にある

claude コアで動く無人のエージェントに、claude.ai のコネクタ（Gmail・Calendar・Docs）のツールを見せない。安全に関わるので、同じ試用で見つかったほかの不具合より先に行う。

## やること

claude コアが起動する子プロセスに `ENABLE_CLAUDEAI_MCP_SERVERS=false` を常に渡す。その後、同じことを自前でしていた自動リファクタの `without_connectors` を消す。

## 読むべきファイル・実行推奨Grep

**直す場所を確かめるため（優先度: 高）**

- 読む: `workflow/agentflow/src/agentflow/cores/claude/core.py` の `build_options` — `env` の組み立て
- 読む: `workflow/agentflow/src/agentflow/cores/claude/test_claude_core.py` の `test_build_options` — `env` を完全一致で比べている
- 読む: `workflow/agentflow-workflows/src/agentflow_workflows/auto_refactor/agents.py` の `without_connectors` と `_run_once`

**消し残しを無くすため（優先度: 高）**

- Grep: `without_connectors|CONNECTORS|ENABLE_CLAUDEAI`（`maintenance/`・`workflow/`）

## 触るファイル

### 変更

- `workflow/agentflow/src/agentflow/cores/claude/core.py` — `env` に常に入れる
- `workflow/agentflow/src/agentflow/cores/claude/test_claude_core.py` — `provider` の有無の両方で入ることを確かめる
- `workflow/agentflow/src/agentflow/cores/claude/AGENTS.md` — 「挙動」に 1 項目
- `workflow/agentflow-workflows/src/agentflow_workflows/auto_refactor/agents.py` — `without_connectors`・`CONNECTORS` と、使わなくなる import を削除
- `workflow/agentflow-workflows/src/agentflow_workflows/auto_refactor/tests/test_loop_parts.py` — `test_connectors_are_hidden_only_during_a_call` と、使わなくなる import を削除
- `workflow/agentflow-workflows/src/agentflow_workflows/auto_refactor/tests/test_campaign.py` — 偽のコアの `CONNECTORS` の確認を削除
- `workflow/agentflow-workflows/src/agentflow_workflows/auto_refactor/AGENTS.md` — `without_connectors()` で包む規則を削除

## 決定事項・注意点／落とし穴

| 決定                                                              | 理由                                                                                                                                          |
| ----------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------- |
| `strict_mcp_config` ではなく環境変数で外す                        | 自動リファクタで効果を確かめてあるのは環境変数。`strict_mcp_config` がアカウントのコネクタにも効くかは確かめていない                          |
| `ClaudeAgentOptions` の `env` に渡し、`os.environ` は変えない     | SDK は継承した環境変数を `options.env` で上書きするので、利用者が `true` にしていても外れる。並行する呼び出しやテストの子プロセスにも漏れない |
| `workflow/claude-docker` は変えない                               | アカウントではなくコンテナ内の中継を使い、`strict_mcp_config` も付いている                                                                    |
| コアの変更を先にコミットし、`without_connectors` の削除は後にする | 間で止まっても、自動リファクタにコネクタが見える状態にならない                                                                                |

- `workflow` に他者の未コミットの変更があると、ポインタのコミットが止まる。残っていたら、終わるのを待つかユーザーに相談する。
- `cores/AGENTS.md` のコア一覧の日付は更新しない。3 ワークフローを通した確認の日付で、ここでの 1 回の呼び出しは当たらない。
- 自動リファクタの採用の基準（ゲート・プロンプト）は変えないので、`trial` の測り直しは要らない。
- コネクタを有効に戻す設定キーは作らない（2026-12-26 ユーザー決定）。使っているワークフローが無く、要るときに足せばよい。

## ルール更新ポイント

- `cores/claude/AGENTS.md` の「挙動」に、コネクタを常に外すことと、その理由（`setting_sources=[]` では外れない、無人のエージェントに見せない、費用）を書く。
- `workflow/agentflow-workflows/src/agentflow_workflows/auto_refactor/AGENTS.md` の該当の規則を消す。

## 進め方

- **実行主体**: メイン。
- 検証: `uv run pytest workflow/agentflow/src/agentflow/cores` と `uv run pytest workflow/agentflow-workflows/src/agentflow_workflows/auto_refactor/tests`。
- 実際の確認: `ClaudeCore.build_options` のオプションで、短いプロンプトを read-only・費用の上限 $0.1 で 1 回流す。`init` メッセージの `tools`・`mcp_servers` にコネクタが無いことを見る。変更前のコードでも 1 回流し、コネクタが出ることを確かめておく（出なければ、この確認では効果を判定できない）。スクリプトは scratchpad に置き、コミットしない。
- 直した不具合ごとに、直す前のコードで落ちるテストを付ける。1 つの不具合を 1 コミットにする（単独で戻せるように）。
- ほかのエージェントも同じツリーで作業しているので、着手前とコミット前に、このリポジトリで `git status` を見る。自分のものでない変更は、ステージも退避もしない。

## 中断メモ

- **済んだこと**: コアでコネクタを外す変更とテスト（`029639b`）。実際の呼び出しの `init` の `mcp_servers` は、変更前が Docs・Calendar・Gmail の 3 つ、変更後は空。利用者の環境変数が `true` でも空だった
- **残り**: `without_connectors` と関連するテスト・規則の削除、アンブレラのポインタの更新
- **次にやること**: 「触るファイル」の `auto_refactor` の 4 ファイルを直し、そのテストを流す
- **再開条件**: `plans/auto-refactor-speed` の作業の未コミットの変更（`tests/test_campaign.py` を含む）がコミットされること。同じファイルを触るので、今は分けてコミットできない

## 報告事項

- `init` の時点ではコネクタの状態が `pending` で、変更前でも `tools` にはコネクタのツールが出ない。効果は `mcp_servers` で判定する。

## 完了記録
