---
type: Plan Step
---

# Step 2: 引数を LoopOptions と LoopHooks にまとめる

## やること

`run_loop()` の引数を、起動する人が選ぶもの（`LoopOptions`）と、ワークフローが渡す処理（`LoopHooks`）の 2 つの dataclass にまとめる。ランナーの `run()` も `LoopOptions` を受け取り、`run_todo_loop()` が 1 回だけ組み立てる。

| 今の引数                                                             | 移す先                                                                  |
| -------------------------------------------------------------------- | ----------------------------------------------------------------------- |
| `max_iterations`・`max_stagnant`・`commit`・`commit_branch_prefixes` | `LoopOptions`                                                           |
| `verify`・`verify_timeout`・`require_verify`                         | `LoopOptions`                                                           |
| `fix_final_verify`（関数か None）                                    | `LoopOptions.fix_final_verify`（真偽値）と `LoopHooks.fix_call`（関数） |
| `prepare`・`after_run`・`made_progress`・`finished`・`commit_titles` | `LoopHooks`                                                             |
| `stagnant_message`・`remaining_message`                              | `LoopHooks`                                                             |
| `workdir`・`on_event`・`log_file`・`recorder`                        | `run_loop()` の引数のまま                                               |

## 読むべきファイル・実行推奨Grep

**呼び出し側を漏れなく直すため（優先度: 高）**

- Grep: `run_loop\(|resolve_loop_limits|run_todo_loop|fix_final_verify` をアンブレラ全体で — 呼び出し元がプラン作成時から増えていないこと
- 読む: `agentflow-workflows/src/agentflow_workflows/command.py` の `add_loop_args`・`check_args`・`run_todo_loop`
- 読む: 2 つのランナーの `run()` — `verify` はシステムプロンプトの組み立てにも使う

**テストの補助関数を直すため（優先度: 高）**

- 読む: `agentflow/src/agentflow/common/test_loop.py` の `run_test_loop`、`agentflow-workflows/src/agentflow_workflows/conftest.py` の `run_workflow`、2 つのランナーのテストの `go`
- 読む: `agentflow-workflows/src/agentflow_workflows/test_cli.py`・`test_command.py` の、`run` を偽物に差し替えるテスト — `log_file`・`argv`・`on_event` をキーワード引数で受け取る前提

## 触るファイル

### 変更

- `agentflow/src/agentflow/common/loop.py` — 2 つの dataclass、`LoopOptions` を作る関数（`resolve_loop_limits()` を置き換える）、`run_loop()` と `_iterate()` の引数
- `agentflow/src/agentflow/common/test_loop.py` — 補助関数と、`resolve_loop_limits()` のテスト
- `agentflow-workflows/src/agentflow_workflows/command.py` — `run_todo_loop()` の組み立て
- `agentflow-workflows/src/agentflow_workflows/todo_runner/todo_runner.py`、`todo_detail_runner/todo_detail_runner.py` — `run()` の引数と `run_loop()` の呼び出し
- `agentflow-workflows/src/agentflow_workflows/conftest.py`、`todo_runner/test_todo_runner.py`、`todo_detail_runner/test_todo_detail_runner.py` — 補助関数だけ
- `agentflow-workflows/src/agentflow_workflows/test_command.py` — コマンドラインの値が `LoopOptions` に届くことのテストを足す
- `agentflow-workflows/src/agentflow_workflows/todo/todo_file.py` — docstring の「run_loop の commit_titles」「run_loop の remaining_message」だけ
- 文書: 「ルール更新ポイント」のとおり

## 決定事項・注意点／落とし穴

| 決定                                                                                                                                    | 理由                                                                                                                                                                                                 |
| --------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| どちらの dataclass も変更できない形（frozen）にする                                                                                     | 反復の途中で選択肢が変わらないことを保証する。変わる値は Step 3 のクラスだけが持つ                                                                                                                   |
| `LoopOptions` を作る関数は、設定から上限と許すブランチを埋め、指定があればそれを優先する                                                | 今 `resolve_loop_limits()` と各ランナーに分かれている処理が 1 か所になる。0 を「指定なし」とみなす今の扱いも残す。指定は項目名を並べずにまとめて受け流し、選択肢を足してもこの関数を直さずに済ませる |
| ランナーの `run()` では `LoopOptions` を必須の引数にする                                                                                | 省略時の値を持たせると、設定の上限やブランチの制限を通らない道ができる                                                                                                                               |
| 選択肢どうしの矛盾（`verify` なしの `require_verify`・`fix_final_verify`）は、作る関数ではなく `LoopOptions` 自身が、作られるときに断る | 設定を通さずに直接作るテストでも効く。`recorder` や `fix_call` が要る組み合わせは、`run_loop()` でしか分からないのでそこに残す                                                                       |
| `fix_final_verify` が真なのに `fix_call` が無ければ `ValueError` にする                                                                 | 今は関数の有無が選択そのものなので起こらない。分けたことで黙って無視される道ができるのを防ぐ                                                                                                         |
| `run_loop()` の長い docstring は、項目ごとの説明を dataclass の側へ移す                                                                 | 1 回の順序と終わり方の説明だけを `run_loop()` に残す。選択肢を足すときに docstring も 1 か所で済む                                                                                                   |

- 矛盾を断る時点が早まるので、`run()` をコードから直接呼んだ場合だけ、「作業ディレクトリ:」の行が出る前に例外になる。コマンドからの起動は `check_args()` が先に止めるので変わらない。
- `run_workflow` は `minimal_agent` でも使う。`LoopOptions` を渡すのは、設定に反復の上限を持つワークフローだけにする。
- `run_workflow` と `go` は、今と同じキーワード引数（`max_iterations=`、`commit=` など）を受け取り、中で `LoopOptions` に詰め替える。項目名は並べず、dataclass の項目の一覧から振り分ける（選択肢を足すたびに直すのを防ぐ）。`test_contract.py`・`test_output.py`・`test_loop_endings.py` は変えない。
- `test_loop.py` の `run_test_loop` は、`fix_final_verify` に関数を渡す今の書き方を受け取り、真偽値と `fix_call` に分ける。
- `--verify` を付けないとき、コマンドは `None` を持つ。`LoopOptions` には空のタプルで入れる。
- `uv tool` で入れた `agentflow-workflows` は、このリポジトリのコードを直接読む。2 つのパッケージを別々のコミットにすると、間の状態で起動できない。同じコミットに入れ、編集を始める前に実行中のランナーが無いことを確かめる。

## ルール更新ポイント

- `agentflow/src/agentflow/common/AGENTS.md`: `loop.py` の行と「反復で使う側が渡すもの」の表を `LoopHooks` に合わせる。選択肢を足すときに直す 3 か所を「変更するとき」に書く
- `agentflow/AGENTS.md`: 「反復の中身」を `LoopHooks` に
- `agentflow/src/agentflow/common/docs/commit-and-verify.md`: `fix_final_verify` を作る関数の名前
- `agentflow/src/agentflow/common/docs/run-records.md`: 「`run_loop` の `finished`」と `remaining_message` の渡し先
- `agentflow-workflows/src/agentflow_workflows/AGENTS.md`: 反復するワークフローの書き方に、`run()` が `LoopOptions` を受け取ることを足す
- `agentflow-workflows/src/agentflow_workflows/todo/AGENTS.md`: 2 か所の `run_loop(...=)` を `LoopHooks(...=)` に
- `agentflow-workflows/dogfood/backlog.md`: 「`run()` の引数を dataclass にまとめる」を「済」に移す

## 作業単位

- [x] `LoopOptions` と `LoopHooks` の追加、`run_loop()` と 2 つのランナーとコマンドの載せ替え、テストの補助関数、文書（引数の名前を案内しているので、コードと同じコミットに入れる）
- [ ] backlog

確認:

- 概要の「テスト」の 2 つが通り、`git diff` に `test_contract.py`・`test_output.py`・`test_loop_endings.py` が無いこと。`test_loop.py` と 2 つのランナーのテストの差は、補助関数と `resolve_loop_limits()` のテストだけであること。
- `agentflow-workflows todo_runner --help` と `todo_detail_runner --help` の出力が前後で同じこと。

## 計画との差分

- 新しい関数は `resolve_loop_options()`。`test_loop.py` には、補助関数と置き換えたテストのほかに、許すブランチが設定から入ることと、`fix_call` の渡し忘れを断ることのテストを足した（どちらも新しい振る舞い）。既存のテストの本体と期待値は変えていない。
- テストの詰め替えは `conftest.py` の `with_loop_options()` に 1 つだけ置き、`run_workflow` と 2 つの `go` が使う。

## 進め方

- **実行主体**: メインエージェント。
