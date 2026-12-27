---
type: Plan
status: implementing-in-progress
steps: # 上から実行順
  01-verify-transport: done
  02-ask-core: done
  03-cli: done
  04-docs-and-trial: done
  99-wrap-up: paused # 削除の了承待ち
---

# 実行中のエージェントが質問できるようにする（`--ask`）実装プラン - 概要

## 要件

- `todo_runner`・`todo_detail_runner` に `--ask` を付けると、動いているエージェントが質問ツールで起動者に質問し、答えを受け取って同じセッションで続きを進める。付けなければ、今と何も変わらない。
- Claude Code・Codex などが起動者のとき、質問が来たことに自動で気づき、コマンド 1 つで答えられる。人間も別の端末から答えられる。
- 答えが来なくても止まり続けない。時間切れなら、エージェントが質問に添えた「答えが無いときの進め方」で進む。
- 質問の形と答え方は、どのコアでも同じにする。

対象外:

- `minimal_agent`（実行記録を持たない動作確認用）と `auto_refactor`（無人が前提）。
- claude・codex 以外のコア。`--ask` を付けると起動時にエラーで止める。仕組みは共通なので、後から 1 コアずつ足せる。
- 起動者から話しかける介入（質問されていないのに指示を足す、途中で止めて方針を変える）。
- 起動した端末の中でそのまま答える入力欄、OS の通知。
- 前の実行の質問と答えを、続きから再開した実行へ渡すこと。残す必要がある決定は、エージェントが `NEXT.md` に書く。

## 起動者から見た流れ

```mermaid
sequenceDiagram
    participant L as 起動者（Claude Code など）
    participant W as todo_runner --ask
    participant A as エージェント
    L->>W: バックグラウンドで起動（run_id が出る）
    L->>L: asks wait <run_id> をバックグラウンドで実行
    A->>W: 質問ツールを呼ぶ（待つ）
    W-->>L: asks wait が質問を出して終わる = 起動者に通知が届く
    L->>L: 会話から分かるなら自分で決める。分からなければユーザーに聞く
    L->>W: asks answer <run_id> <番号> ...
    W-->>A: ツールの結果として答えが返る
    L->>L: asks wait をもう一度（実行が終わるまで繰り返す）
```

`asks wait` を「質問が来たら終わるコマンド」にするのが要点。Claude Code はバックグラウンドのコマンドが終わると自動で呼び戻されるので、画面を監視し続けなくてよい。その仕組みが無い起動者は、時間を区切った `asks wait` を繰り返す。

## 実装ステップ

1. [01-verify-transport.md](01-verify-transport.md) — 自作の MCP ツールが claude・codex で動き、長く待てることを実 API で確かめる（課金あり）
2. [02-ask-core.md](02-ask-core.md) — コア `agentflow`: 質問の置き場、MCP サーバー、待っている間の時計、反復への組み込み
3. [03-cli.md](03-cli.md) — `agentflow-workflows`: `--ask`、`asks` コマンド、実行記録の表示
4. [04-docs-and-trial.md](04-docs-and-trial.md) — 文書・スキルと、Claude Code から起動した通しの試行（課金あり）
5. [99-wrap-up.md](99-wrap-up.md) — 報告事項と完了記録

## 主要な決定事項

| 決定                                                                                          | 理由                                                                                                                                                                                                                     |
| --------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| 組み込みの ASK ツールは使わず、自作する                                                       | コアごとに形も使える条件も違い、無いコアもある。Codex は、SDK の要求ハンドラーで待つとイベントの読み取りまで止まる（`openai_codex/client.py` の `_reader_loop`）。自作なら背景の説明や「答えが無いときの進め方」も持てる |
| ツールは stdio の MCP サーバー 1 つで配る                                                     | claude・codex の両方に設定だけで渡せる。copilot_cli などへ広げるときも同じものを使える。コアごとに書くのは設定の形だけになる                                                                                             |
| 質問と答えは、実行ディレクトリのファイルで受け渡す                                            | エージェント・ワークフロー・起動者が別プロセスでも成り立つ。ポートも常駐サーバーも要らず、そのまま記録に残る                                                                                                             |
| 同じセッションの中で待つ（いったん終わって、答えを添えて呼び直す方式にしない）                | 読んだファイルと途中の考えを捨てずに済む。呼び直しは、MCP を渡せないコアに広げるときの代案として残す                                                                                                                     |
| 質問には「答えが無いときの進め方」（`fallback`）を必ず書かせる                                | 時間切れでも実行が無駄にならない。起動者は、急いで答えるべきか、任せてよいかを判断できる                                                                                                                                 |
| 選択肢は 0〜4 個。自由記述の答えはいつでも受ける。1 回の呼び出しで質問は 1 つ                 | Claude Code の AskUserQuestion（選択肢は 2〜4 個）に移しやすい大きさにする。背景（`context`）は長さを絞らない Markdown にして、表現の自由度はそこで取る                                                                  |
| 有効にするのは `--ask` だけ。`config.toml` には上限だけを置く                                 | 答える人がいるかは起動のたびに違う。設定で常に有効にすると、定期実行が時間切れまで待つ                                                                                                                                   |
| 質問を待つ時間は、1 回の上限（`timeout_seconds`）に数えない。`--max-total-minutes` には数える | 前者はエージェントの暴走を止める上限で、待つのは暴走ではない。後者は `--wait` と同じく、実時間の上限                                                                                                                     |

## 変更/新規ファイル一覧

### 新規

- `agentflow/src/agentflow/common/{ask,ask_mcp}.py` と `test_ask.py`・`test_ask_mcp.py`
- `agentflow/src/agentflow/common/docs/ask.md`
- `agentflow-workflows/src/agentflow_workflows/asks.py`・`test_asks.py`
- `agentflow-workflows/docs/asks.md`

### 変更

- `agentflow/src/agentflow/common/{interface,run,loop,config,run_record,fake_core}.py` と対応するテスト
- `agentflow/src/agentflow/cores/{claude,codex}/core.py` と対応するテスト
- `agentflow-workflows/src/agentflow_workflows/{command,cli,runs}.py` と対応するテスト、`test_contract.py`
- `agentflow-workflows/config.example.toml`
- 文書とスキル（[Step 4](04-docs-and-trial.md#触るファイル)）

## ルール更新ポイント

- `agentflow/src/agentflow/common/AGENTS.md`・`common/docs/ask.md`（Step 2）: ファイルの役割、質問の形、待っている間の時計の扱い
- `agentflow/src/agentflow/cores/AGENTS.md`（Step 2）: コアが質問ツールに対応するときに守ること
- `agentflow-workflows/docs/asks.md`（Step 3）: `asks` コマンドの使い方
- `_plugin/workflow-tools/skills/agentflow-cli/SKILL.md`（Step 4）: 起動者のエージェントの手順

## 進め方

- **実行主体**: メインエージェントが `steps` の順に進める。各ステップが前の形に依存するので分担しない。課金のある Step 1・4 は、始める前にユーザーに伝える。
