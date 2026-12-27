---
type: Plan
status: ready
steps: # 上から実行順
  write-tags: todo # セッション ID が分かった時点で、タグを 1 行書く
  wrap-up: todo
---

# agentflow が起動したセッションにタグを付ける 実装プラン

## やること

環境変数 `AGENTFLOW_SESSION_TAGS=1` のとき、agentflow が起動したセッションのタグを `agent-logs` のタグのファイルに書く。`agent-logs` の一覧・集計・保管で、agentflow 経由かどうかと、ワークフロー・実行・回数が分かるようになる。

着手の条件:

- agent-compat の `plans/agent-logs-remote` の Step 2 が終わっていること（タグの書式と、専用 home の読み取り）。
- `common/AGENTS.md` などにある `agentflow-run-control` の未コミットの変更が、コミットされていること。

## 読むべきファイル・実行推奨Grep

**書く場所を決めるため（優先度: 高）**

- 読む: `agentflow/src/agentflow/common/run.py` の `run_agent` — 全コアが通る。`handle_event` が `session` の通知から ID と専用 home を受け取っている
- Grep: `emit("session"` — 通知しないコア（agy）は、結果の `session_id` で初めて分かる
- 読む: `agent-compat/logs/agent-logs/README.md` のタグの節 — 書式の正本

**決まりを確かめるため（優先度: 中）**

- 読む: `agentflow/AGENTS.md`・`agentflow/src/agentflow/test_layering.py`、`common/env.py`

## 触るファイル

### 新規

- `agentflow/src/agentflow/common/session_tags.py`・`test_session_tags.py`

### 変更

- `agentflow/src/agentflow/common/run.py` とそのテスト
- `agentflow/src/agentflow/common/AGENTS.md` — ファイルの一覧と、環境変数の説明
- `agentflow-workflows/.env.example`・`agentflow-workflows/AGENTS.md`・`_plugin/workflow-tools/skills/agentflow-cli/SKILL.md`（`requires_env`）
- `agentflow` と `agentflow-workflows` の `conftest.py`（前者は無ければ新規）

## 決定事項・注意点／落とし穴

| 決定                                                                    | 理由                                                                                                |
| ----------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------- |
| 既定では書かない。環境変数で入れる                                      | 作業先の外に書くので、使う人が選ぶ。`~/.config/agentflow/.env` に書けば、端末の全ワークフローで効く |
| `agent-logs` を import も起動もせず、決まった書式の 1 行を追記する      | agentflow は配布されるライブラリで、`agent-logs` が無い環境でも動く                                 |
| ID の通知を受けた時点で書き、終了時に ID が違うか未記録ならもう一度書く | 途中で強制終了した実行にもタグが残る                                                                |
| 書けなくても実行は止めない。警告を 1 回だけ出す                         | 記録のために本体の作業を失わない                                                                    |

- 書くタグ: `via=agentflow`、`agentflow.workflow`・`agentflow.component`・`agentflow.core`・`agentflow.run_id`・`agentflow.iteration`。値が無いものは書かない。プロンプト・目標・タスク名は入れない。
- ツール名は `agent-logs` の名前に直す（`agy`→`antigravity`、`copilot_cli`→`copilot`）。
- 専用 home で動く codex・copilot_cli は、`root` に絶対パスを書く。これが無いと `agent-logs` から見えない。
- cline は、記録が agentflow 独自の形式なので `agent-logs` では読めない。タグは書くが `root` は書かず、対象外と文書に書く。
- 使い捨てのクローンの中で動くと、専用 home ごと消える。消える前に `push` しない限り、保管されない。
- テストでは `AGENT_LOGS_STATE_DIR` を必ず一時フォルダに向ける。`agentflow-workflows` のテストも `run_agent` を通るので、両方の `conftest.py` で環境変数を消し、場所を差し替える。
- `workflow/issue-to-pr` は agentflow を通らず、自前でエージェントを呼ぶので対象外。要るなら同じ書式で書けばよい。

## ルール更新ポイント

- `agentflow/src/agentflow/common/AGENTS.md`: コアを足すときに、ツール名の対応も足すこと。

## 進め方

- **実行主体**: メインエージェント。最後に claude と codex で 1 回ずつ実際に動かし、`agent-logs sessions --tag via=agentflow` に出ることを確かめる。費用がかかるので、先にユーザーに伝える。

## 報告事項

- [ ] agentflow が起動した codex は、ログの起動元が `codex_vscode` になっている（専用 home の 3 件すべて。プラン作成時）

## 完了記録
