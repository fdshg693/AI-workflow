---
type: Plan Step
---

# Step 1: 終わり方を固定するテスト

## やること

`run_loop()` の終わり方ごとに、次の 4 つをまとめて比べるテストを足す。製品のコードは変えない。

- 標準出力の全文
- 終了コード（例外で終わる回は例外の型）
- `meta.json` の `exit_code`・`stop_reason`・`error`・`limits`
- `iterations/` の下にできたファイルの一覧と、エージェントを呼んだ回数

既存の `test_loop.py` は 8 種類の `stop_reason` をすべて通るが、画面の全文と記録を一緒に見るものは無く、次の組み合わせは `test_loop.py` に無い。

| `stop_reason`     | 今のテストに無い組み合わせ                                                                |
| ----------------- | ----------------------------------------------------------------------------------------- |
| `all_done`        | 検証・コミット・修正反復を全部付けたときの画面の順番。上限の回で修正を見送ったときの記録  |
| `prepare_stopped` | 2 回目以降の反復で止まる場合。`require_verify` を付けても検証を流さないこと               |
| `agent_failed`    | 修正反復で失敗したときの画面。検証とコミットの後に中断の文が出る順番                      |
| `stagnant`        | 検証が失敗し続けている場合                                                                |
| `max_iterations`  | 検証が失敗したまま上限に達した場合（検証の警告は出ない）                                  |
| `commit_failed`   | 画面の文。修正反復でのコミットの失敗                                                      |
| `cancelled`       | 外からのキャンセル（今は `KeyboardInterrupt` だけ）。修正反復の途中での中断               |
| `error`           | `prepare`・`after_run`・`finished` が例外を投げた場合。保存済みのファイルがどこまで残るか |

加えて、すべてのコールバックを記録し、1 回分の呼び出しの順番（`prepare` → エージェント → `after_run` → 検証 → `commit_titles` → `finished` → `made_progress`）を 1 件で固定する。

次の 3 つは、上の 4 つを比べても順番の違いが表れないので、専用に確かめる。

- 起動時に全完了のとき、`stop.json` を書いてから検証を流す: 検証コマンドの側で `stop.json` があるかを見る。
- 修正反復で、`before/` の写し → 見出し → `fix_call` の順になる: `fix_call` の中で state ファイルを消し、画面にも 1 行出す。
- 修正反復の `prompt.md` に、検証の失敗文を足した後のプロンプトが残る: 中身を比べる。

## 読むべきファイル・実行推奨Grep

**今の振る舞いを写し取るため（優先度: 高）**

- 読む: `agentflow/src/agentflow/common/loop.py` — `run_loop()` の docstring と `_iterate()` の全体
- 読む: `agentflow/src/agentflow/common/test_loop.py` — 補助関数 `run_test_loop`・`run_commit_loop`・`make_commit_setup`・`fix_setup`
- 読む: `agentflow/src/agentflow/common/verify.py` の `VerifyResult.summary` — 画面に秒数と Python のパスが出る

**書き方をそろえるため（優先度: 中）**

- 読む: `agentflow-workflows/src/agentflow_workflows/todo_runner/test_output.py`、`conftest.py` の `capture_stdout` — 出力の全文比較と、実行 ID の置き換え
- 読む: `agentflow/src/agentflow/common/fake_core.py` — 例外と失敗の台本

## 触るファイル

### 新規

- `agentflow/src/agentflow/common/test_loop_endings.py`

### 変更

- `agentflow/src/agentflow/common/AGENTS.md` — `loop.py` を変えたら流すテストとして 1 行

## 決定事項・注意点／落とし穴

| 決定                                                                       | 理由                                                                               |
| -------------------------------------------------------------------------- | ---------------------------------------------------------------------------------- |
| 期待値はテストの中に文字列で書く（自動で書き直すスナップショットにしない） | 失敗したときに期待値を作り直して通す道を作らない。既存の `test_output.py` と同じ形 |
| `run_loop()` は `test_loop.py` の補助関数を通して呼ぶ                      | Step 2 で引数の形を変えても、このファイルは 1 文字も変えずに済む                   |
| リファクタの後もテストを残す                                               | 後の 3 つの機能も同じ場所を変える。数秒で終わる                                    |
| 既存の `test_loop.py` は、重なっても消さない                               | 1 つの性質を見るテストのほうが、落ちた理由が分かりやすい                           |

- 検証の秒数、一時フォルダのパス、実行 ID、コミットのハッシュ、Python のパスは置き換えてから比べる。置き換えが広すぎると違いを見落とすので、対象はこの 5 つに限る。
- 外からのキャンセルは、`run_test_loop` が中で `anyio.run` を呼ぶので、テストの側から囲めない。`FakeStep` の `action` の中で、実行中のタスクを取り消して起こす。
- コミットの失敗は、既存のテストと同じく署名を失敗させて起こす。修正反復だけで失敗させるには、修正反復の `IterationCall` を作る処理の中で設定を変える。Git の出すエラーの文は版で変わるので、先頭の「コミットに失敗しました」までを比べる。
- 今の振る舞いに不具合らしいものを見つけても、このプランでは直さず、そのまま固定して報告事項に書く。

## ルール更新ポイント

- `agentflow/src/agentflow/common/AGENTS.md`: 「変更するとき」に、`loop.py` を変えて `test_loop_endings.py` の期待値が変わるなら、振る舞いの変更として扱うことを書く

## 作業単位

- [x] 終わり方ごとのテストと呼び出し順のテスト、AGENTS の 1 行

確認:

- テストが違いを見つけられることを、`loop.py` を一時的に壊して確かめる。少なくとも、検証とコミットの順番を入れ替える、`finished` を前進の判定の後にする、修正反復で `last_checked` を更新しない、起動時の検証を保存しない、`stop.json` を検証の後に書く、`fix_call` を記録の開始より前に呼ぶ、失敗文を足す前のプロンプトを記録する、の 7 つで落ちること。確かめたら元に戻し、`git diff` に `loop.py` が無いことを見る。

## 進め方

- **実行主体**: メインエージェント。
