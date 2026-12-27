---
type: Plan Step
---

# Step 3: _iterate() をクラスに分ける

## やること

`_iterate()` と、その中の 4 つの関数を、1 回の起動の状態を持つ内部クラスに置き換える。`run_loop()` の引数と振る舞いは変えない。

- 状態: 直前の検証の失敗文、最後の検証の結果、停滞の回数。
- メソッドの分け方: 全体の繰り返し、1 回分の実行（呼び出しと記録）、検証、コミット、全完了のときの終わり方（起動時の検証と修正反復）、次へ進むかの判定。
- `run_loop()` に残すもの: 組み合わせの検査、`--commit` の起動前の検査、記録の開始と終了、例外の扱い。

目安は、`loop.py` の全関数で認知的複雑度を 10 以下にすること。今は `_iterate` が 29（backlog の記録は 27）、`execute` が 14、`run_loop` が 12。

## 読むべきファイル・実行推奨Grep

**順番を変えないため（優先度: 高）**

- 読む: `agentflow/src/agentflow/common/loop.py` の全体
- 読む: `agentflow/src/agentflow/common/run_record.py` の `begin_iteration` から `save_commit` まで — 記録は呼ぶ順番に依存する
- 読む: `agentflow/src/agentflow/common/docs/run-records.md`、`commit-and-verify.md` — 順番の仕様

**測り方（優先度: 中）**

- 実行: アンブレラのルートで `uv run --project maintenance/scripts python -m lizard -Ecognitive --csv workflow/agentflow/src/agentflow/common/loop.py` — 行の最後の数字が認知的複雑度

## 触るファイル

### 変更

- `agentflow/src/agentflow/common/loop.py`
- `agentflow/src/agentflow/common/AGENTS.md` — `loop.py` の説明
- `agentflow-workflows/dogfood/backlog.md`

## 決定事項・注意点／落とし穴

| 決定                                                                   | 理由                                                                                                                                     |
| ---------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| クラスは内部用（先頭に `_`）にし、使う側には `run_loop()` だけを見せる | 途中のメソッドを外から呼べると、順番の約束が崩れる                                                                                       |
| 1 回分の結果に、その回の検証の結果も含める                             | 今は `last_checked` を介してしか読めない。検証の失敗を前進の判定に使う機能を足すときに、判定の引数を変えずに済む                         |
| コミットの失敗は、通常の反復と修正反復で同じ 1 か所で受ける            | 今は同じ文と戻り値が 2 か所にある                                                                                                        |
| `recorder` が無い場合の分岐は残す。何もしない記録係は作らない          | 2 つのランナーは必ず渡すが、`test_loop.py` の多くは渡さずに呼ぶ。偽の記録係を作ると、`RunRecorder` に項目を足すたびに 2 つ直すことになる |
| 複雑度の目安を満たすためだけの細切れはしない                           | 数字は手段。10 を少し超えても読みやすいなら、理由を完了記録に書いて止める                                                                |

変えてはいけない順番（Step 1 のテストが見張る）:

- 起動時に全完了なら、`stop.json` を書いてから、`require_verify` の検証を流す。
- 修正反復は、記録の開始 → 見出しの表示 → `fix_call` → 実行の順。`todo_detail_runner` は `fix_call` の中で結果ファイルを消すので、`before/` の写しより前に呼ぶと記録が変わる。
- エージェントが失敗した回も、検証とコミットをしてから中断の文を出す。
- `finished` は、コミットの後、前進の判定の前。
- 失敗文は、エージェントに渡す直前に足し、足した後のプロンプトを記録する。

## ルール更新ポイント

- `agentflow/src/agentflow/common/AGENTS.md`: `loop.py` の行に、内部クラスが状態を持ち、`run_loop()` が検査と記録の開始・終了を受け持つことを書く
- `agentflow-workflows/dogfood/backlog.md`: 「`_iterate` を分割する」を「済」に移す

## 作業単位

- [x] クラスへの置き換えと AGENTS・backlog

確認:

- 概要の「テスト」の 2 つが、テストのファイルを 1 つも変えずに通ること。
- 複雑度を測り直し、前後の値を完了記録に書く。
- `uv run --isolated --package agentflow --with pytest pytest workflow/agentflow/src/agentflow/common` で、コアだけを入れた環境でも通ること。
- 残りのテストを裏で 1 回流す。`agentflow-workflows` は、その AGENTS の「テスト」にある並列のコマンド（`uv run --directory workflow/agentflow-workflows pytest -n 4 --dist worksteal`、2 分ほど）、コアは `uv run pytest workflow/agentflow/src`。落ちたら、変更前のコミットでも落ちるかを、そのテストだけで確かめる。
- 実際のエージェントで 1 回動かす（下の「進め方」）。

## 進め方

- **実行主体**: メインエージェント。
- 実際のエージェントでの確認は課金を伴うので、流す前にユーザーに聞く。一時リポジトリで、小さな目標を `todo_runner --commit --verify` で 1 回動かし、`agentflow-workflows runs show` の表示とコミットを見る。流さない場合は報告事項に残す。
