---
type: Plan Step
---

# Step 4: ドッグフーディング 1 — 易しい題材を最初から最後まで通す

## やること

易しい整理を `plan_runner` に任せ、依頼 1 回からプランの削除まで通るかを見る。見つかった問題は `plan_runner` とコアに反映する。

題材: `playwright-app` の設定をカタログにまとめる。`docs/coding-conventions.md` の「既存コードの移行」に残っている 1 件で、`config.py` に直書きした既定モデルを、見本付きの `config.toml` とエイリアスに移す。

依頼文は「coding-conventions の『既存コードの移行』に残っている playwright-app を揃えて」だけにする。補足しなくても進むかを見るため。

## 計画との差分

- 依頼から削除まで 1 回の起動で通った（`all_done`、9 反復、$8.13、承認待ちを除いて約 23 分）。採点は [findings](../../agentflow-workflows/dogfood/findings/20261228T112424Z-plan_runner-b7a9.md)
- 直したもの: 読むだけの役への過剰な拒否（claude コア）、実行中の `runs show` の合計、`docs/asks.md` の古い説明、見本の 1 回の上限。段階の動きは変えていないので、`plan_runner/AGENTS.md` は直していない
- 題材を調べる役がこのファイルを読み、採点の基準が見えていた。結果は割り引いて見る

## 読むべきファイル・実行推奨Grep

**題材を採点するため（優先度: 高）**

- 読む: `docs/coding-conventions.md` の 1・2 と「既存コードの移行」、`playwright-app/scripts/vertical_slice/config.py`
- Grep: `AI_MODEL|DEFAULT_MODEL|get_model`（`playwright-app/`）— 直し漏れ

**記録を読むため（優先度: 中）**

- 読む: `agentflow-workflows/docs/runs.md`、`agentflow-dogfood` スキルの `references/findings-template.md`

## 触るファイル

### 新規

- `agentflow-workflows/dogfood/findings/<run_id>.md`

### 変更

- `plan_runner/` とコア — 見つかった問題の修正。すぐ直さないものは `dogfood/backlog.md` へ
- 題材のファイルは、題材のプラン（`plans/` に別に作られる）に従う

## 決定事項・注意点／落とし穴

**見ること**

| 見ること                                                | 目安                                                                     |
| ------------------------------------------------------- | ------------------------------------------------------------------------ |
| ユーザーの入力の回数                                    | 依頼、プランの承認、削除の承認の 3 回と、必要な質問だけ                  |
| 要らなかった質問、聞くべきなのに勝手に決めたこと        | どちらも 0 件                                                            |
| 承認の前に、プラン以外を変えたか                        | 0 件                                                                     |
| ルールの守り方（`steps`、作業単位ごとのコミット、lint） | 漏れなし                                                                 |
| スキルの使い方                                          | コミットは `committing` で行っている。要る場面で使わなかったスキルが無い |
| 成果物                                                  | 見本の設定で読み込みが通り、規約の表から 1 行消えている                  |
| 費用と時間                                              | 役ごとに記録し、上限の値を決める材料にする                               |

- 題材を agentflow の外から選んだのは、動いている `plan_runner` が自分のコードを書き換えるのを避けるため。
- 起動と質問の取り次ぎは、普段の使い方と同じく Claude Code から行う。手順の外の助言はしない。助言が要ったら、それ自体を問題として記録する。
- 課金を伴う。起動の前に `--max-total-cost-usd` の値をユーザーと決める。Step 3 で決めた数え方（起動し直しても累計、次の役の 1 回分の余りが要る）も一緒に伝える。
- Playwright を実際に動かす確認には OpenAI の課金が要る。要るかどうかを `plan_runner` が聞いてくるかも見る。

## ルール更新ポイント

- `config.example.toml`: 実測で決めた上限
- 直した動きは `plan_runner/AGENTS.md`

## 作業単位

- [x] 題材を通す（コミットは題材のプランに従う）
- [x] findings と、見つかった問題の修正

## 進め方

- **実行主体**: 題材は `plan_runner`。起動・取り次ぎ・採点・修正はメインエージェント。
