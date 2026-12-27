---
type: Plan Step
---

# Step 1: 記録と表示

`{AR}` は `workflow/agentflow-workflows/src/agentflow_workflows/auto_refactor`。

## やること

1. サイクルの途中の不合格（足したテストのゲート・変更のゲート・レビュー）を、回ごとに状態へ残し、`report.md` に載せる。「変更がありません」のときは、直す役の最後の答えも載せる。
2. 「とくに見てほしい変更」に、見逃された不具合の数と場所を 1 行で足す。
3. 機械で決められなかった点の定型文は「とくに見てほしい変更」から外し、「採用した変更の根拠」へ、レビューの答えと組にして移す。
4. やり直すサイクルから、中断した回の注意と途中の記録を消す。
5. `auto-refactor list` に、クローンにあるコミットの数を足す。
6. `scope.toml` から、終わったプランの対象外 2 つを消す。

## 読むべきファイル・実行推奨Grep

**記録がどこで捨てられているかを確かめるため（優先度: 高）**

- 読む: `{AR}/cycle.py` の `run`・`_protect`・`_refactor`・`_edit`・`_notes`
- 読む: `{AR}/campaign.py` の `_recover`・`_close`・`_note_side_effects`
- 読む: `{AR}/state.py` の `Cycle`・`State.from_dict`
- 読む: `{AR}/report.py` の `render`・`_evidence`・`_adopted`

**確認事項の文の種類を知るため（優先度: 中）**

- Grep: `review.append|review \+=|review = ` を `{AR}/gate.py`・`measure.py` に

**既存のテストの形に合わせるため（優先度: 中）**

- 読む: `{AR}/tests/test_campaign.py` の `test_both_kinds_are_adopted_and_reported`・`test_gate_failure_is_fixed_once`・`test_rejections_are_discarded_and_not_retried`・`test_resume_after_a_kill`
- 読む: `{AR}/tests/test_cli.py` の `test_other_commands`

## 触るファイル

### 変更

- `{AR}/state.py` — `Cycle` に、途中の不合格を順に持つ項目を足す
- `{AR}/cycle.py` — 途中の不合格の記録、見逃しの要約、確認事項と答えの組
- `{AR}/campaign.py` — `_recover` で途中の記録を消す
- `{AR}/report.py` — 途中の不合格と、確認事項への答えの表示
- `{AR}/workspace.py`・`{AR}/cli.py` — 作成時のコミットから増えたコミットの数と、`list` の表示
- `{AR}/scope.toml` — `classify-rollup-cleanup` と `cline-adapter-split` の対象外を消す
- `{AR}/tests/test_campaign.py`・`test_cli.py`
- `{AR}/README.md` — 「結果を読む」
- `maintenance/docs/auto-refactor.md`・`maintenance/plugin/skills/running-auto-refactor/SKILL.md`

## 決定事項・注意点／落とし穴

| 決定                                                                             | 理由                                                                                                                               |
| -------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| `cycle.reason` は今のまま最後の 1 回だけにし、途中の分は別の項目に持つ           | `reason` は台帳（`decisions.jsonl`）に写り、次の候補選びの表示にも使われる                                                         |
| 途中の不合格は、破棄だけでなく採用したサイクルにも載せる                         | 先の回のレビューが何を指摘したかは、採用の監査でこそ要る                                                                           |
| 見逃しは「N 個: 場所…」の 1 行にまとめる。定型文の移動先には混ぜない             | 1 件ずつ並べると最大 20 行になり、また埋もれる。答えは `review-*.json` に残る                                                      |
| 「とくに見てほしい変更」に残すのは、軽微な指摘・見逃し・テストの追加・大きい差分 | 確認事項はレビューが 1 つずつ答えていて、答えと並べて読むほうが判断できる。消さずに移すので、監査の材料は減らない（AGENTS の規則） |
| `list` は「未コミット N 件・コミット M 件」と出し、取り込み済みかは判定しない    | `cherry-pick` で取り込むと SHA が変わり、正しく判定できない。消してよいかはスキルの手順で確かめる                                  |
| `cline-adapter-split` も消す（ラフ案には無い）                                   | このプランも完了して削除済み（`8578bc1`）。`agent-compat/logs/agent-logs/` を外しておく理由が無くなった                            |

- 足す項目には既定値を付ける。無いと、前の版で作ったキャンペーンの `state.json` を `resume` で読めない。
- 直す役の答えは、`report.md` と状態にだけ書く。**レビューのプロンプトに入れない**（AGENTS の規則）。`test_both_kinds_are_adopted_and_reported` の最後の確認がこれを見ている。
- 確認事項の番号は、`_notes(gate)` の並びと `review.checks` の `item` で対応する。`checks` は番号順とは限らないので、位置ではなく `item` で引く。
- レビューの不合格を `Review.feedback()` のまま残すと「確認事項 3 が満たされない」と番号だけになる。確認事項の文も一緒に残す。
- `_recover` で消すのは、注意・途中の不合格・見てほしい点など、やり直すと作り直されるものだけ。`calls` は費用の計算に使うので消さない。`cycles/NN/` に残る中断前の回のファイルは消さない（証跡）。
- `_close` の「途中で止めた」は、止まっている間の `report.md` には要るので残す。
- `report.md` のセルは `_cell` が切り詰める。確認事項の文は長いので、文を短く、答えを長めに取る。

## 計画との差分

- `{AR}/plan.py` も変えた。`Review.problems(notes)` が、確認事項の文も入れた不採用の理由を返す。`feedback()` の文面（直す役へのプロンプトと `reason`）は変えていない。
- やり直しのときは、項目を 1 つずつ消さず、番号・候補・`calls` だけを引き継いだ新しい `Cycle` に置き換える。後から項目を足しても、消し忘れない。
- 作業単位 2 と 3 は 1 コミットにまとまった。

## ルール更新ポイント

- `maintenance/docs/auto-refactor.md` の「限界」から「`report.md` の破棄の理由は最後の 1 回だけ」を消す。
- `running-auto-refactor` の手順 3 の 5 から、「理由は最後の 1 回だけ」と「変更がありません」の調べ方を消し、`report.md` の途中の不合格を読むように直す。手順 6 に、`list` のコミットの数を見ることを足す。

## 作業単位

- [x] 途中の不合格の記録と表示、やり直しのときの消去（破棄・採用・再開の 3 つのテスト）
- [x] 見逃しの要約と、確認事項と答えの移動
- [x] `list` のコミットの数と、`scope.toml` の掃除
- [x] 文書とスキルの更新、クローンでの確認
- [x] `maintenance/` の文書とポインタのコミット

## 進め方

- **実行主体**: メイン。
- 検証: `uv run --directory workflow/agentflow-workflows pytest src/agentflow_workflows/auto_refactor -n 4 --dist worksteal`。加えて [概要の「進め方」](00-overview.md#進め方)のクローンでの確認。
