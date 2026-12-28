# todo/ — `todo.json` / `NEXT.md` の処理

[`todo_runner`](../todo_runner/AGENTS.md) と [`todo_detail_runner`](../todo_detail_runner/AGENTS.md) が使う部品と、記録の表示（[`runs.py`](../runs.py)）が使う読み取り。ワークフローではないので `entries.py` の一覧には入れない。片方だけが使う処理（detail・`RESULT.json`・タスクの `model` など）は、そのワークフローのフォルダに置く。

コアは何を反復しているかを知らないので、`todo.json` から決まることはここで作り、[コアの引数](../../../../agentflow/src/agentflow/common/AGENTS.md#反復で使う側が渡すもの)として渡す。

## ファイル

- `todo_file.py` — `todo.json` の読み込み・完了数の集計・全完了の判定・残りのタスク数・新しく done になったタスク。コアに渡すものは次の 3 つ
  - `newly_done_titles_between()` → `LoopHooks(commit_titles=)`
  - `remaining_message()` → `LoopHooks(remaining_message=)`
  - `resume_note()` → `RunRecorder(resume_note=)`
- `handoff.py` — `NEXT.md` の読み取りと消去

## 2 つのワークフローに共通の動き

- **上限（反復の回数・`--max-total-cost-usd`・`--max-total-minutes`）で止まったとき**: `todo.json` の残りのタスク数と「`todo.json` を残したまま同じ目標・同じ `--workdir` で起動し直すと続きから始まる」ことを表示する。起動し直したとき `--max-iterations` は残りの分でよい。費用と時間は起動ごとに 0 から数える。止めるのは `NEXT.md` を空にする前なので、引継ぎは次の起動に渡る（`--wait` のやり直しを見送って止まったときは空にした後なので渡らない。中身は記録の `before/` に残る）
- **やり直し（`--wait`）**: 失敗した呼び出しの変更も `todo.json` も元に戻さず、同じプロンプトに「途中の変更が残っているかもしれない」と足して呼び直す。todo_runner では、失敗した呼び出しが `done` にしたタスクと合わせて、1 反復で 2 件 `done` になることがある。todo_detail_runner は、やり直す前に `RESULT.json` を消す
- **費用の上限を使えるか**: todo_runner は実際に使うモデル 1 つで決める。todo_detail_runner は `allowed_models` と、タスクに model が無いときに各コンポーネントで決まるモデルの全部が claude でなければ、起動時に断る
- **続きからの起動**: 未完了の `todo.json` がある状態で起動すると、続きにあたる前の実行を `meta.json` の `resumed_from` に残す（探し方は[実行記録](../../../../agentflow/src/agentflow/common/docs/run-records.md)）。`todo.json` が無い・壊れている・全完了なら続きとみなさない
- **コミットの件名**: その回に新しく done になったタスク名。無ければ outcome（[反復ごとのコミットと検証](../../../../agentflow/src/agentflow/common/docs/commit-and-verify.md)）
- **コミットしない state ファイル**: `todo.json` / `NEXT.md`（todo_detail_runner は `RESULT.json` も）
- **最後の検証の修正反復（`--fix-final-verify`）**: `todo.json` を保護し、プロンプトで「`todo.json` は変えない・新しいタスクを作らない」と伝える。モデルは、todo_runner は `worker`、todo_detail_runner は最後の反復と同じもの
