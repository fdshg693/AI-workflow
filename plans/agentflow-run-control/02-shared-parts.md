---
type: Plan Step
---

# Step 2: 3 つの部品を共通層に作り、auto_refactor を載せ替える

## やること

`auto_refactor/agents.py` から、互いに知らない 3 つの部品を `agentflow/common/` に移す。

| 部品                 | 受け取るもの                                                         | 返すもの                                                                                 |
| -------------------- | -------------------------------------------------------------------- | ---------------------------------------------------------------------------------------- |
| `retry.py`（待ち方） | 失敗した `AgentResult` と今の時刻                                    | 「何秒待ってやり直す」か「やめる」と、その理由（1 回の上限・認証・過負荷・その他の失敗） |
| `budget.py`（予算）  | 全体の上限、使った額と秒数、次の呼び出しの上限、これから待つ秒数     | 続けてよいか、`max_cost`・`max_minutes` のどちらで止めるか                               |
| `answer.py`（答え）  | エージェントの最後の発話。聞き直すときは、元のプロンプトと誤りの理由 | 最後の `json` ブロックの中身か例外。聞き直しのプロンプト                                 |

`auto_refactor` に残すもの: `Stop` と `CycleFailed`、台帳と `inflight`、画面の文、実際の sleep、1 回の呼び出しを 1 反復として記録すること、2 回目も誤りなら候補を破棄すること。

## 読むべきファイル・実行推奨Grep

**今の判定を写し取るため（優先度: 高）**

- 読む: `agentflow-workflows/src/agentflow_workflows/auto_refactor/agents.py` の全体
- 読む: `agentflow-workflows/src/agentflow_workflows/auto_refactor/tests/test_campaign.py` の `test_limits`・`test_waits_for_the_usage_limit_without_discarding`・`test_failures_that_stop_the_campaign`
- Grep: `OutputError|last_json` を `auto_refactor/` で — import を直す場所

**2 つ目の使い手に合うかを確かめるため（優先度: 高）**

- 読む: [03-loop-budget.md](03-loop-budget.md) と [04-loop-wait.md](04-loop-wait.md)、`agentflow/src/agentflow/common/loop.py` の `_Loop`

## 触るファイル

### 新規

- `agentflow/src/agentflow/common/{retry,budget,answer}.py`
- `agentflow/src/agentflow/common/{test_retry,test_budget,test_answer}.py`

### 変更

- `agentflow-workflows/src/agentflow_workflows/auto_refactor/agents.py`
- `agentflow-workflows/src/agentflow_workflows/auto_refactor/{candidates,plan}.py` — `OutputError` の import だけ
- `agentflow-workflows/src/agentflow_workflows/auto_refactor/tests/test_loop_parts.py` — import だけ
- 文書: 「ルール更新ポイント」のとおり

## 決定事項・注意点／落とし穴

| 決定                                                                       | 理由                                                                                          |
| -------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------- |
| 待つ長さとやり直す回数は今の値のまま、`retry.py` の定数にする              | `auto_refactor` で使ってきた値。設定で変えたい理由はまだ無い                                  |
| やり直しの残り回数は、呼び出し 1 つごとに作るオブジェクトが持つ            | 今も呼び出しごとに数え直している                                                              |
| 予算の部品は状態を持たない                                                 | `auto_refactor` の額と時間は `State` に保存され、再開で引き継ぐ。部品が別に数えると二重になる |
| `answer.py` は「取り出す」と「聞き直しの文を作る」に分け、呼び出しはしない | `auto_refactor` は同期、これから作るワークフローは非同期で呼ぶ                                |
| `OutputError` は `answer.py` に移し、`agents.py` には残さない              | 使うのは `auto_refactor` の中だけなので、一度に直せる                                         |

- 境目の比べ方を変えない。時間は「上限以上で止める」、費用は「足すと上限を超えるなら止める」。両方に当たるときは時間が先。
- 聞き直しのプロンプトは 1 文字も変えない。前後で同じ文字列になることを、移す前の文をテストに書いて確かめる。
- 利用上限の待ちには回数の上限が無い。止めるのは予算の役目なので、`retry.py` の説明に「時間の上限と一緒に使う」と書く。
- 使う側の名前（ワークフロー名、`RESULT.json` など）を共通層に書かない。`test_layering.py` が止める。
- `test_campaign.py` は変えない。変えないと通らないなら、振る舞いが変わっている。

## ルール更新ポイント

- `agentflow/src/agentflow/common/AGENTS.md`: 3 つのファイルの行
- `agentflow-workflows/src/agentflow_workflows/auto_refactor/AGENTS.md`: `agents.py` の行に、判定は共通層のものを使うこと

## 作業単位

- [ ] `retry.py` と `budget.py` を作り、`auto_refactor` の待ちと上限を載せ替える
- [ ] `answer.py` を作り、JSON の受け取りと聞き直しを載せ替える

確認:

- 概要の「テスト」の 3 つと `auto_refactor` のテストが通り、`git diff` に `test_campaign.py`・`prompts/`・`gate.toml` が無いこと。
- `auto_refactor/AGENTS.md` の規則により、仕組みを変えたコミットの前には、変更を当てたクローンで全テスト・全解析・コミット時の検査を通す。このステップでは、2 つの作業単位の変更をまとめて 1 回、最後のコミットの前に行う。課金は無い。
- プロンプト・モデル・ゲートは変えないので、課金を伴う `trial` は流さない。

## 進め方

- **実行主体**: メインエージェント。
