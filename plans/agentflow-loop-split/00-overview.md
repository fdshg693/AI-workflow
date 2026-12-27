---
type: Plan
status: implementing-in-progress
steps: # 上から実行順
  01-pin-endings: done
  02-options-and-hooks: in-progress
  03-split-iterate: todo
  99-wrap-up: todo
---

# 反復ループの分割 実装プラン - 概要

## 要件

- 反復に選択肢を 1 つ足すとき、直す場所を「コマンドラインの定義と組み立て（`command.py`）」「`LoopOptions`」「使う処理」の 3 つにする。今はこのほかに、2 つのランナーの `run()` の引数と受け渡し、`run_loop()`、`_iterate()` も直す。
- `common/loop.py` の `_iterate()` を、状態を持つクラスとメソッドに分ける。
- コマンドから起動したときの振る舞いは変えない。画面、終了コード、実行記録、コミット、エージェントに渡すプロンプトが前後で同じになる。

対象外:

- 新しい機能（実行全体のコスト上限、中断した実行の再開、検証の失敗の扱い）。後のプランで足す。
- `run_agent()`、コアの `run()`、`RunRecorder`、`todo_detail_runner` の `prepare()`。
- `auto_refactor`。`run_loop()` を使っていない。
- `--commit` と `--verify` の差し込み式の部品化。

## 実装ステップ

1. [01-pin-endings.md](01-pin-endings.md) — 終わり方ごとの画面・終了コード・記録を固定するテストを、今のコードに対して足す
2. [02-options-and-hooks.md](02-options-and-hooks.md) — 引数を `LoopOptions` と `LoopHooks` にまとめ、2 つのランナーとコマンドを載せ替える
3. [03-split-iterate.md](03-split-iterate.md) — `_iterate()` をクラスに分ける
4. [99-wrap-up.md](99-wrap-up.md) — 報告事項と完了記録

どのステップの後で止めても使える状態になる。

## 主要な決定事項

| 決定                                                                                            | 理由                                                                                                                                  |
| ----------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------- |
| 古い呼び方は残さず、一度に置き換える                                                            | `run_loop()` を呼ぶのは 2 つのランナーと `test_loop.py` だけ（アンブレラ全体を検索して確認）                                          |
| 起動する人が選ぶものは `LoopOptions`、ワークフローが渡す処理と文は `LoopHooks` に入れる         | 選択肢は 2 つのランナーを素通りするだけなので、まとめて渡せばランナーを直さずに足せる                                                 |
| `on_event`・`log_file`・`recorder` は `run_loop()` の引数に残す                                 | 反復の決まりではなく、出力先。`recorder` はランナーが作る                                                                             |
| `cli_model` と `max_turns` は `LoopOptions` に入れず、ランナーの `run()` の引数に残す           | ランナーが `IterationCall` を作るときに使い、ループは読まない。`max_turns` は claude だけの上限で、コアのループに置くと意味が合わない |
| `LoopOptions` は、設定と指定を合わせる 1 つの関数で作る（`resolve_loop_limits()` を置き換える） | 反復と停滞の上限、許すブランチは `config.toml` から来る。作る場所が分かれると、`commit_branch_prefixes` を入れ忘れて既定に戻る        |
| テストの本体は書き換えず、呼び出しをまとめている補助関数だけを直す                              | 期待値に手を付けないので、前後で同じことを同じテストで確かめられる                                                                    |
| `loop.py` は 1 ファイルのままにする                                                             | 今 372 行。説明を項目ごとに移しても大きくは増えず、分けると一緒に直すファイルが増える                                                 |

`LoopOptions` と `LoopHooks` の境目は、後で足す 3 つの機能を当てはめて確かめた:

| 機能                 | 直す場所                                                                                                                                  |
| -------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- |
| 実行全体のコスト上限 | `command.py`、`LoopOptions` に 1 項目、ループの「次へ進むか」の判定。新しい終わり方なので `StopReason` も。ランナーは変えない             |
| 検証の失敗の扱い     | `command.py`、`LoopOptions` に 1 項目、ループの前進の判定。その回の検証の結果を判定が読める必要があるので、Step 3 で 1 回分の結果に含める |
| 中断した実行の再開   | 主に `command.py`（workdir と目標を前の記録から決める）と `RunRecorder`。`LoopOptions` にはほとんど影響しない                             |

## 変更/新規ファイル一覧

### 新規

- `agentflow/src/agentflow/common/test_loop_endings.py`

### 変更

- `agentflow/src/agentflow/common/loop.py`、`test_loop.py`
- `agentflow-workflows/src/agentflow_workflows/command.py`、`conftest.py`
- `agentflow-workflows/src/agentflow_workflows/todo_runner/{todo_runner,test_todo_runner}.py`
- `agentflow-workflows/src/agentflow_workflows/todo_detail_runner/{todo_detail_runner,test_todo_detail_runner}.py`
- `agentflow-workflows/src/agentflow_workflows/test_command.py`、`todo/todo_file.py`（docstring だけ）
- 文書: 「ルール更新ポイント」のとおり

## ルール更新ポイント

- `agentflow/src/agentflow/common/AGENTS.md`（Step 1〜3）: `loop.py` の説明、「反復で使う側が渡すもの」の表、選択肢の足し方
- `agentflow/AGENTS.md`（Step 2）: 「使う側が渡すもの」の `run_loop()` のコールバックの書き方
- `agentflow/src/agentflow/common/docs/commit-and-verify.md`（Step 2）: `--fix-final-verify` の節が指す `loop.py` の引数の名前
- `agentflow/src/agentflow/common/docs/run-records.md`（Step 2）: `finished` と `remaining_message` の渡し先
- `agentflow-workflows/src/agentflow_workflows/AGENTS.md`、`todo/AGENTS.md`（Step 2）: 反復するワークフローの書き方と、渡し先の名前
- `agentflow-workflows/dogfood/backlog.md`（Step 2・3）: 該当する 2 件を「済」に移す

## 進め方

- **実行主体**: メインエージェントが `steps` の順に進める。同じファイルを続けて直すので、分担しない。`auto_refactor` は agentflow を対象から外しているので使わない。ドッグフーディング（`--runner main`）でもできるが、公開の引数を決める作業が中心なので選ばない。
- **テスト**: 作業単位ごとに、アンブレラのルートで次の 2 つを同時に流す。プラン作成時（2026-12-28）は 218 件が 14 秒、222 件が 7 秒で、すべて成功。
  - `uv run pytest workflow/agentflow/src/agentflow/common workflow/agentflow/src/agentflow/test_layering.py`
  - `uv run pytest workflow/agentflow-workflows/src/agentflow_workflows --ignore=workflow/agentflow-workflows/src/agentflow_workflows/auto_refactor`
- `auto_refactor` のテストは時間がかかり（並列で 2 分ほど、直列では 10 分以上）、このプランが変えるコードのうち使うのは `command.py` の定数 `PROG` だけなので、作業単位ごとには流さない。Step 3 の終わりに 1 回、裏で流す。
