---
type: Plan Step
---

# Step 3: ワークフロー `plan_runner` を作る

## やること

依頼か既存のプランを受け取り、段階を選んでエージェントを呼び、完了まで進めるワークフローを足す。

```sh
agentflow-workflows plan_runner "<依頼>"                 # 新しく始める
agentflow-workflows plan_runner --plan plans/<name>      # 続きから。手で書いたプランも同じ
```

## 計画との差分

- 題材が決まっているかは `write` が判断する。決まっていなければ `undecided` と答え、アプリが `propose` に回す。候補を選ぶ質問は `propose` が質問ツールで出すので、時間切れなら一番勧めるもので進む（その後にプランの承認がある）。
- 進められるステップが無くなったときの「まとめて聞く」は、承認の仕組みで出す（承認 = もう一度試す、直す = 進め方の指示）。答えが無いまま進めないため。
- 費用は、次に呼ぶ役の 1 回の上限で判定すると決めた。コアには、上限に当たっても続ける選択肢のほかに、前の起動の額の引き継ぎ（`spent_usd`・`on_spent`）と、次の役の額（`next_cost_cap`）を足した。
- 上限に当たって前進が無い回は、停滞に数えず、その場で `agent_failed` で止める。同じ上限に当たり続けて費用だけがかかるのを防ぐ。
- `--verify` を指定したら、失敗したまま完了しない（`require_verify`）。失敗は、次の作業より先に `execute` に直させる。
- 触ったファイルに `plan_runner/answers.py`・`git_state.py`、`docs/asks.md`、`test_config.py`・`todo_detail_runner/test_todo_detail_runner.py`（見本に `effort` を書いたため）を足した。

## 読むべきファイル・実行推奨Grep

**ワークフローの作法を守るため（優先度: 高）**

- 読む: `agentflow-workflows/src/agentflow_workflows/AGENTS.md` の「書き方の約束」と「ワークフローを足すとき」
- 読む: `todo_detail_runner/` — 複数のコンポーネントを `prepare` で選び分ける前例

**プランの状態を正しく読むため（優先度: 高）**

- 読む: アンブレラの `plans/guides/plan-writing.md`・`plan-execution.md` — `status` と `steps` の対応、止める目安、後片付け
- 読む: アンブレラの `plans/lint_plans.py` の `parse_frontmatter`

**起動する側のため（優先度: 中）**

- 読む: `agentflow-workflows/docs/asks.md` の「起動者がエージェントのとき」

## 触るファイル

### 新規（`agentflow-workflows/src/agentflow_workflows/plan_runner/`）

- `plan_runner.py` — CLI と、反復の準備・結果の処理
- `stage.py` — プランの状態と、プランごとの記録から、次の段階を決める（書き込まない純粋な関数）
- `record.py` — プランごとの記録の読み書き
- `plan_file.py` — frontmatter の `status`・`steps` を読む
- `prompts.py` — 役ごとの指示文
- `AGENTS.md`・`CLAUDE.md`・`__init__.py` とテスト

### 変更

- `entries.py`・`command.py`・`conftest.py`・`test_contract.py`・`config.example.toml`、`agentflow-workflows` の文書（`src/agentflow_workflows/AGENTS.md` の表と「書き方の約束」を含む）
- `agentflow/src/agentflow/common/loop.py` とそのテスト — 上限に当たっても続ける選択肢
- `README.md`、`plans/AGENTS.md`、`_plugin/workflow-tools/skills/agentflow-cli/SKILL.md`

## 決定事項・注意点／落とし穴

**役（コンポーネント）**

| 役        | 権限                         | すること                                                                                                          | 見本のモデル |
| --------- | ---------------------------- | ----------------------------------------------------------------------------------------------------------------- | ------------ |
| `propose` | `full`（変更しないよう指示） | 候補を 3 つほど、効果・手間・根拠付きで返す                                                                       | `opus`       |
| `write`   | `full`                       | 調べてプランを書き、指摘と「直す」の答えを反映する                                                                | `opus`       |
| `review`  | `read-only`                  | プランを 1 回見る。最後に全体の差分も見る                                                                         | `opus`       |
| `execute` | `full`                       | 作業単位を 1 つ進め、プランを更新し、コミットする。ステップの最後の単位では、差分の見直しと `done` への更新もする | `sonnet`     |
| `finish`  | `full`                       | 報告事項の行き先を決め、完了記録を書く。承認の後に削除する                                                        | `sonnet`     |

- どの役も、結果（`done` / `blocked`）、要約、後のステップへの影響を、構造化した答えで返す。
- 答えは `IterationCall(answer_schema=)` で求め、`after_run` で `AgentResult.answer` / `answer_error` を読む。得られなくても `status` は `success` のことがある。
- `full` の役には、`denied_commands` で `agentflow-workflows` の `asks answer` と `asks reply` を渡す（コアは使う側のコマンドを知らない）。
- `full` の役には、見本の設定で `options.claude.effort` を書く。省略すると利用者の `effortLevel` が効き、費用が変わる。
- `workflow/` を作業先にすると、アンブレラの `.claude/settings.json` のフック（生成物の保護など）は読まれない。
- 答えの形が違ったとき、`propose` と `review` は 1 回だけ聞き直す。書き込む役は聞き直さず、プランとコミットを見て判定する。
- 最後の `review` には、アプリが、開始コミットから今までの `git diff` を渡す。`execute` がコミットするので、作業ツリーの差分は空になる。引き取ったプランでは、引き取った時点を開始とし、それより前は見ていないと報告に書く。アンブレラ側の変更は、`execute` が答えに書いたコミットだけを足す。

**プランごとの記録**

- 置き場所は `<ログディレクトリ>/plans/`。1 プラン 1 ファイルで、実行（`run_id`）をまたいで使う。
- 持つもの: 元の依頼、プランのパス、済んだ段階、レビューの指摘と「直す」の答え、承認したプランのハッシュ、開始コミット、起動時に既にあった変更の一覧、使った費用の累計、使った `run_id`。
- 書くのはアプリだけ。`protected_paths` に入れ、エージェントが変えたら元に戻す。
- 記録が無いプランを `--plan` で渡されたら、レビューの済み・未済は `status` から決め、承認は必ず取る。

**アプリが確かめること**

- `execute` の後は、答えの文ではなく、`steps` の値、チェックの付いた作業単位、コミットが増えたか、`--verify`（指定したとき）の結果で判定する。変化の無い回は停滞と数える。
- 最初の起動の時点で作業ツリーにあった変更を「他人のもの」として記録し、触らないように役へ渡す。実行中に増えた変更は、誰のものか機械では分からないので、「触るファイル」と照らして `execute` に判断させ、分からなければ質問させる。再開では記録と比べ、増えた分だけを途中の作業として見せる。
- 承認は、`prepare` から `ApprovalRequest` を返して取る（仕様は `common/docs/ask.md` の「承認」）。`context` に、プランの場所、決定事項、依頼との差、残るリスクを入れる。`on_answer` でプランごとの記録に残し、「やめる」なら次の `prepare` で終わらせる。
- 承認は、プランの内容のハッシュで記録する。実装前にプランが変わったら、もう一度承認を取る。実装が始まった後は、目的・利用者・対象外が変わるときだけ、`execute` に質問させる。
- `ready` でも承認の記録が無ければ、必ず承認を取る。手で書いたプランや、途中まで進んだプランの引き取りも同じ。

**止まり方**

- `paused` か `blocked` のステップがあっても、依存しないステップがあれば先に進める。残った分は最後にまとめて聞く。
- 停止の目安に当たったステップは、`write` に残りの組み替えだけをさせて続ける。
- アンブレラのポインタの更新が、他人の未コミットの変更で止まったら、報告事項に書いて先へ進み、次のステップの完了時に試し直す。これだけを理由に `paused` にしない。最後まで更新できなければ聞く。
- 1 回の上限（時間・ターン・費用）に当たっても、前進していれば次の反復で続ける。今の `run_loop` は成功以外をすべて中断するので、選択肢を足す。既定は今のままにし、既存のワークフローの動きは変えない。
- ステップの切り替えでは止まらない。

**質問の決まり（役の指示文に入れる）**

- 聞く: 目的が変わる、課金する実行、外部への書き込み、戻せない操作、本人にしかできない操作
- 聞かない: 読めば分かること、後で直せる実装の細部、「次に進んでよいか」

**そのほか**

- `--ask` は既定で有効にする。答える人がいない実行のためのワークフローではない。
- frontmatter を読む処理は、`lint_plans.py` を import せずに小さく持つ。アンブレラの外でも動かすため。両者の読み方が合うことを、`plans/references/` の見本でテストする（見本が無い環境では飛ばす）。
- `--commit` は使わないので、共通の引数（`add_loop_args`）から分ける。`test_contract.py` の反復のテストは `todo.json` を前提にしているので、前提に依らないケースだけを共通にする。
- 費用の上限は、記録の累計から数え、起動し直しても 0 に戻さない。今の判定は、次がどの役でも、一番高い役の 1 回分の余りを求める。`plan_runner` は次の役が分かるので、その役の額で判定できるかをここで決める。
- 作業単位 1 つでも、`todo_runner` の 1 反復より長い。`max_turns`・`timeout_seconds`・`max_budget_usd` は大きめの仮の値で始め、Step 4・5 の実測で決める。

## ルール更新ポイント

- `plan_runner/AGENTS.md`: 段階の決め方、役、承認の記録
- `docs/workflows.md`・`README.md`・ルートの `README.md`: 使い分けの表と、起動の例
- `plans/AGENTS.md`: 続けて進めるときは `plan_runner` を使う、の 1 行。ルールは書き足さない
- `agentflow-cli` スキル: `plan_runner` の選び方と、承認の取り次ぎ方（`meta.version` を上げる）

## 作業単位

- [x] コア: 上限に当たっても、前進していれば続ける選択肢
- [x] 段階の判定と記録、ワークフロー本体、役の指示文。`entries.py` への登録と同じコミットにする（未登録のフォルダがあると `test_cli.py` が落ちる）
- [ ] 文書とスキル

## 進め方

- **実行主体**: メインエージェント。最後に、一時フォルダの小さなリポジトリと 1 ステップのプランで、実 API で 1 回通す。
