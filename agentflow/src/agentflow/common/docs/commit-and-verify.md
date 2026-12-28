# 反復ごとのコミットと検証

反復するワークフローの `--commit` と `--verify` の仕様。どちらもドッグフーディング用で、既定では無効。記録のファイルは[実行記録](run-records.md)。

## 反復ごとのコミット（`--commit`）

`--commit` を付けると、各反復の後（`after_run` と state の写しの後、異常終了の判定の前）で workdir 配下の差分を `git commit --no-verify` する。実装は [`git_step.py`](../git_step.py)。

- 起動できるのは、workdir が Git のワークツリーで、ブランチが許可した接頭辞（既定 `dogfood/`）で始まり、state ファイル（使う側が `RunRecorder` に渡したもの）以外に未コミットの変更が無く、リポジトリ全体でステージ済みの変更も無いときだけ。満たさなければ実行ディレクトリを作らずに exit 1
- 許可する接頭辞は `config.toml` の省略可能な表 `[git]` の `commit_branch_prefixes`（文字列の配列、既定 `["dogfood/"]`）で変えられる。空の配列・空文字は拒否する（全ブランチで動いてしまうため）。0.2.2 より前の agentflow はこの表を未知のキーとして拒否する
- ステージは `git add -A -- . ':(exclude)<state ファイル>'`（cwd = workdir）。workdir の外と state ファイルはコミットしない（state の推移は実行ディレクトリの写しで追う）
- 異常終了・違反の回もコミットしてから中断する。`--wait` でやり直した回は、最後の呼び出しの後に 1 回だけ検証してコミットする。キャンセル（Ctrl+C）の回はコミットしない。コミットに失敗したら `stop_reason = commit_failed` で中断
- 件名は `dogfood(<workflow>): iter <N> <その回に終わったものの名前（`commit_titles`）、無ければ outcome>`。本文のトレーラは `Run-Id:` / `Iteration:` / `Component:` / `Model:` / `Outcome:`（`success` / `failed` などの status、違反があれば `violation`）/ `Verify:`（`--verify` のときだけ。`pass (<コマンド数>)` か `fail (<何番目>/<実行数>: <終了コード N・タイムアウトなど>)`）
- 作成者は Git の設定のまま。`Co-Authored-By` は付けない（取り込むときに `committing` スキルで正規のコミットを作る）
- 実行からコミットへは `git log --all --grep "Run-Id: <run_id>"`、反復からは `iterations/NN/commit.json`

## 反復ごとの検証（`--verify`）

`--verify "<コマンド>"`（複数回指定可）を付けると、各反復の後（`after_run` と state の写しの後、コミットの前）でアプリがコマンドを workdir を cwd にして順に実行する。実装は [`verify.py`](../verify.py)。

- コマンドは `shlex.split` で分け、シェルを通さない。環境変数は `env KEY=VALUE cmd` の形で渡す。引用符の閉じ忘れなどは起動時に引数エラー
- 最初に失敗したコマンドで止める。コマンドごとの上限は `--verify-timeout`（秒、既定 600）。超えたらプロセスグループごと（Windows は `taskkill /T` で子孫ごと）止めて失敗にする
- 検証コマンドがファイルを書き換えてもよい（`ruff format` など）。書き換えは直後のコミットに入る
- 失敗したら、出力の末尾を次の反復のプロンプトの末尾に「前回の検証結果（失敗）」として足す（`iterations/NN/prompt.md` にも残る）。直前の反復の失敗だけで、持ち越さない
- システムプロンプトの末尾に、検証コマンドの一覧と「アプリが各反復の後に実行し、失敗を次の反復に渡す。テストの実行・確認だけのタスクは作らない」を足す（`common/verify.py` の `verify_guidance`。`--verify` が無ければ足さない）。成功は伝えない
- 失敗しても実行は止めず、前進判定にも使わない。異常終了の回も検証して記録する
- 最後の検証が失敗したまま全タスクが完了したら、完了の行の後に「警告: 最後の検証が失敗したまま全タスクが完了しました（<コマンド> — <終了コードなど>）」と出す。終了コードは既定では 0 のまま（`all_done` と 0 を前提にしたスクリプトのため）
- `--require-verify`（`--verify` が要る。無ければ起動時に引数エラー）を付けると、そのとき終了コードを 1 にする。`stop_reason` は `all_done` のまま。起動時点で全完了なら、検証を 1 回走らせて終了コードを決める（その回の `iterations/01/` に `stop.json` と `verify.json` が並ぶ）
- `--fix-final-verify`（`--verify` が要る。無ければ起動時に引数エラー。`--require-verify` と組み合わせ可）を付けると、反復の中で全タスクが完了した時点で最後の検証が失敗していて、`--max-iterations` に余りがあれば、次の番号で「検証の失敗を直すことだけ」をする反復を 1 回だけ足す（`common/loop.py` の `LoopOptions.fix_final_verify`。その回の呼び出しは使う側が `LoopHooks.fix_call` で作る）。プロンプト・モデル・書き換えさせないファイル（`protected_paths`）は使う側が決め、プロンプトの末尾に通常どおり失敗の出力を足す
  - 修正反復では `after_run`・完了判定・前進判定をしない。その後の検証の結果だけで終わり方が決まる（通れば 0。失敗なら上と同じ警告で、`--require-verify` なら 1）。`stop_reason` は `all_done`、異常終了なら `agent_failed`。`--wait` を付けていれば修正反復の失敗もやり直し、やり直すと実行全体の上限に当たるなら `max_cost`・`max_minutes`（終了コード 1）で終わる
  - 起動時点で全完了のとき（`prepare` が 0）と、上限の回に全完了したときは足さない（後者は「上限に達しているため修正の反復はしません」と出す）。`--max-total-cost-usd`・`--max-total-minutes` に当たるときも、理由を出して足さず、`all_done` のまま終わる。修正の余地を残すなら `--max-iterations` をタスク数より 1 つ以上多めに取る
  - 記録: `result.json` に `fix_final_verify: true`、`--commit` なら件名 `iter <N> 最後の検証の修正 <outcome>` とトレーラ `Fix-Final-Verify: yes`。`runs show` は OUTCOME に `（修正）` を添え、その回の検証を最後の検証として扱う
- エージェントにはシェルを見せないままだが、検証コマンド（pytest など）はエージェントが書き換えたコード（`conftest.py` を含む）をユーザーの権限で実行する。使い捨ての worktree・自分のリポジトリ・安いモデルの範囲で使う。コマンドと出力はプロンプトに入るので、秘密情報を含む・出すコマンドは渡さない
- リポジトリの外の worktree では、アンブレラの設定を明示する（`-c <アンブレラ>/pyproject.toml --rootdir <worktree>`、`ruff --config <アンブレラ>/pyproject.toml`）。editable で入っているパッケージ（`automation` / `issue_to_pr` など）は `env PYTHONPATH=<worktree>/<pkg>` を付けないとメインのチェックアウトのコードを import する
