---
name: agentflow-dogfood
# 前提: アンブレラ（fdshg693/AI）を clone し、workflow/ と対象のリポジトリ（--repo。サブモジュールかアンブレラ）がメインのチェックアウトであること。worktree の中からは動かない。
#   workflow/agentflow-workflows/config.toml と agentflow-workflows/.env（メインのチェックアウトのもの。dogfood.py が --config と環境変数で渡す）で使うコアが動くこと。課金を伴う
#   codex コアは workflow/agentflow-workflows/logs/codex_home で codex login 済みであること（先に mkdir -p。無いと codex が止まる）
# 依存スキル: committing（取り込み）、agent-logs-cli・claude-logs-investigate（セッションの全文）、systematic-debugging（失敗の切り分け）
#   どれも workflow/.links.yaml の Junction で見える
# registry/ai-tools.yaml には載せない（このリポジトリ専用）
description: Runs one dogfooding cycle of workflow/agentflow and workflow/agentflow-workflows — has todo_runner (Claude sonnet by default, or a Codex alias) fix a task from agentflow-workflows/dogfood/backlog.md or a prepared refactoring chunk in any repository of the umbrella (workflow by default, --repo for other submodules or the umbrella) in a throwaway dogfood/<slug> git worktree with per-iteration commits and verification, then reads the run record by run_id, writes findings about the workflow itself, and cleans up. Use when the user asks to dogfood agentflow (formerly wrapper), try todo_runner on a real task in this repository, evaluate a dogfood run, write agentflow findings, or clean up dogfood worktrees.
meta:
  tag: []
  description: no description
  version: 1.1.0
---

# agentflow のドッグフーディング

`todo_runner` にこのリポジトリのコードを直させ、成果物よりも**ワークフローに足りないもの**（findings）を集める。1 サイクルは下の 7 手順。手順の分かりにくさ自体も findings に書く。

パスの約束: `<S>` = `${CLAUDE_SKILL_DIR}/scripts/dogfood.py`、`<W>` = メインのチェックアウトの `workflow/`、`<U>` = アンブレラ。実行記録は `<W>/agentflow-workflows/logs/` に残り、`uv run --project <U> python -m agentflow_workflows.runs <list|show ...> --log-dir <W>/agentflow-workflows/logs` で引く（下では `runs` と略す。`start` の出力にもそのまま出る）。

## 1. ネタを選ぶ

`<W>/agentflow-workflows/dogfood/backlog.md` から 1 つ選び、ユーザーに対象ネタと課金（1 実行 $1 以内。sonnet の実測は 1 反復 平均 $0.08、6〜7 反復で $0.34〜0.52。Codex は USD が取れない）を確認する。粒度と目標の書き方、静的解析の指摘などをまとめて直すときの目標文の型と上限は [references/task-ideas.md](references/task-ideas.md)。モデルの選び方は [`model-comparison.md`](../../../agentflow-workflows/dogfood/model-comparison.md)。大きいネタは分けて backlog に戻す。

worktree は `--base HEAD` から作るので、試したい変更（スキルや agentflow の直し）がメインのチェックアウトにコミット済みか先に確かめる。

## 2. 起動する

```sh
python <S> start --slug <slug> (--goal "<目標>" | --goal-file <path>) [--repo <repo>] [--runner main|worktree] \
  --verify-preset <preset> [--package <dir> ...] [--verify "<cmd>"]... [-- <todo_runner の引数>]
```

- Bash の**バックグラウンド実行**で起動する（終わるまで戻らない。完了の通知を待つ）
- `--repo`: worktree を作るリポジトリ。アンブレラからの相対パスで、`.gitmodules` のサブモジュールかアンブレラ（`.`）。既定は `workflow`。アンブレラの worktree はサブモジュールを checkout しないので、`maintenance/` などアンブレラ本体だけを直す実行に使う
- `--goal-file`: 長い目標（対象表を含むもの）はファイルで渡す。worktree の外（`<U>/temp/` など）に置く。中に置くとコミットに混ざる
- 目標文のパスは `--repo` からの相対で書く（worktree のルートはそのリポジトリ）。アンブレラ基準（`tools/...`）で書くとエージェントが読み替えに迷う
- `--verify-preset`:
  - agentflow を直すなら `agentflow`（コアと `agentflow-workflows` の両方を検証する）、`automation` / `issue-to-pr` を直すならその名前（どれも `--repo workflow` 専用）
  - それ以外の Python は `python-package --package <dir>`（ruff format・ruff check・pytest）。`--import-root` の既定は `<dir>/src` があれば `src`、無ければ `.`。テストが import 元の外にあれば `--test-path`（例: `mcps` の `dynamic_prompt` は `--test-path server/tests`）、落ちて当然のテストは `--deselect`（`--package` 基準の nodeid）
  - 複数のパッケージをまとめて直すなら、`none` にして `--verify` をパッケージの数だけ並べる（プリセットの `--package` は 1 つの検証の組しか作れない）。TS/JS もプリセットが無いので同じ
  - テストの無いスクリプトは `ruff-only --package <dir>`、文書だけなら `none`。中身はスクリプトの `verify_commands`
- 検証はアンブレラの venv で動くので、次の 2 つは worktree の変更を確かめられない。対象の選び方と `--deselect` に効く
  - editable インストールとコンソールスクリプトはメインのチェックアウトを指す。CLI をサブプロセスで呼ぶテストはメインのコードを試す
  - gitignore されたローカル設定（例: `tools/llm/aim/models.json`）は worktree に無い。それを読むテストは落ちる
- 既定は `--model sonnet --max-iterations 6`。モデルはアンブレラの `registry/models.yaml`（SSOT）の daily に合わせている。Codex は `config.toml` のエイリアス（例 `terra`）を渡すと、起動コマンドの extra がそのコアのもの（`codex`）になる。`--max-turns` などは `--` の後に書く
- `--runner`: todo_runner を動かすコード。`worktree` は worktree のコード（コアと使う側の両方の `src` を `PYTHONPATH` に入れた `python -m`）、`main` はメインのチェックアウトの agentflow。既定は `--repo workflow --verify-preset agentflow` のときだけ `worktree`。agentflow 以外を直す実行や、直される側のコードでループを動かしたくない実行は `main`
- 設定と `.env` はメインのチェックアウトの `agentflow-workflows/config.toml`・`.env`、ログは `<W>/agentflow-workflows/logs/`
- 出力の末尾の `--- dogfood ---` に `run_id`・worktree・次のコマンドが出る

## 3. 記録を読む

```sh
runs show <run_id>                                  # 反復ごとの outcome・コスト・コミット・検証
runs show <run_id> --iteration N --events --prompt  # state の差分・イベント・渡したプロンプト
git -C <worktree> log --format='%h %s%n%(trailers)' dogfood/<slug>
git -C <worktree> diff <base>..dogfood/<slug>                        # 成果物
```

エージェントが何を見てどのツールを呼んだかは、`show` の末尾に出る `uv run --project <U> agent-logs show claude:<session_id>` で読む（使い方は agent-logs-cli スキル）。同じ失敗が前の実行にもあったかは `agent-logs search "<語>" --project <worktree>`。CLI の出力がおかしいときは claude-logs-investigate スキルで形式を確かめる。

`agent.jsonl` や `logs/runs/` を直接 grep しない。`runs` で読めないことがあれば、それも findings（記録・観測の不足）にする。
`runs show` の DONE 列で確認だけのタスクが作られていないか、複数 DONE の警告が必要かを見る。最後の NEXT.md が全完了を示しているか、VERIFY 列の要約で反復ごとの検証がすべて pass/fail かを確認する。

## 4. findings を書く

失敗・停滞・検証の失敗があった回は、systematic-debugging スキルの手順で原因を切り分けてから書く。推測で「モデルが弱い」で済ませない。

`<W>/agentflow-workflows/dogfood/findings/<run_id>.md` に [references/findings-template.md](references/findings-template.md) の形で書く。1 サイクルで実行を複数回したら実行ごとに 1 ファイル。モデルは `runs show` の実 ID（エイリアスではなく）と、そのときの `registry/models.yaml` の `reviewed_at` を必ず書く（モデルが変わったあとに結論を読み直せるように）。分類:

| 分類               | 入れるもの                                                                     |
| ------------------ | ------------------------------------------------------------------------------ |
| ワークフローの欠陥 | ループ・前進判定・中断・コミット・検証の振る舞いがおかしい                     |
| プロンプト         | 指示が足りない・曖昧で、エージェントが迷った（パスの迷走、todo.json の書き方） |
| 共通層・コア       | `common/` やコアの不具合・上限・権限                                           |
| 記録・観測の不足   | 評価に要る情報が `runs`・記録から取れなかった                                  |
| 課題の選び方       | ネタが難しすぎた・目標が曖昧だった（backlog やこのスキルの直し）               |

## 5. 取り込むか捨てる

squash した差分（`git diff <base>..dogfood/<slug>`）をユーザーに見せ、取り込むと言われたときだけ取り込む。

- `git -C <repo> merge --squash dogfood/<slug>`（`<repo>` は `--repo` のメインのチェックアウト。`start` の出力の「取り込み」）のあと、committing スキルでそのリポジトリの作業ブランチにコミットする（lefthook あり、`--no-verify` は使わない）。本文に `Dogfood-Run: <run_id>` を入れる
- `--repo` がサブモジュールなら、続けてアンブレラで `git add <repo>` してポインタを更新する（2 段階コミット）
- 静的解析の指摘を直す実行では、解消数を数える。起動前に `python <S> count --repo <repo> --tool <tool> [--rule <rule>]...`（`<U>/temp/static-analysis/report.json` を読む）で件数を控え、`merge --squash` の後・コミットの前に `<U>` で `just analyze --only <tool>` を流して同じ `count` を取り直す。捨てる実行では `uv run --project <U> ruff check --config <U>/maintenance/scripts/analysis/ruff-analysis.toml --statistics <worktree>/<dir>` を起動前の base と比べる
- 取り込む前に、触ったファイルへ同じ解析用の設定（`ruff-analysis.toml`）で ruff を流す。検証の ruff は標準の設定なので、直した跡に出た別の指摘（SIM102 → PERF401 など）は検証を通っても残る
- `todo.json` / `NEXT.md` はコミットに含まれていない（state ファイルは除外されている）
- 捨てる場合も findings は残す

## 6. 片付ける

```sh
python <S> cleanup --slug <slug> [--repo <repo>]
```

ブランチ上の `Run-Id` と、worktree を workdir にした実行のすべてに findings があるか確かめてから、worktree とブランチを消す。findings の欠けや未コミットの変更（キャンセルした回）があると止まる。中身を確かめて、捨ててよいとユーザーが言ったときだけ `--force`。`--repo` を省くと `dogfood/<slug>` を持つリポジトリを探す。一覧は `python <S> list [--repo <repo>]`。

## 7. backlog を直す

findings の改善案を `backlog.md` に足す（agentflow 自身の改善を含む）。済んだネタには findings へのリンクを付けて消すか「済」にする。このスキルの手順に不足があれば、このファイルを直す。

## 止める条件

- 1 実行が $1 を超えそう、または同じネタで 2 回続けて前進しない → ネタを分ける（課題の選び方）
- 記録が取れない・コミットが壊れる → サイクルを止め、agentflow を直すのを先にする

## やってはいけないこと

- worktree の中の `dogfood.py` を実行する（アンブレラが見つからないので止まる）。必ずメインのチェックアウトの `<S>`
- dogfood ブランチを push する、メインのブランチへ直接 merge する（取り込みは squash + committing だけ）
- `--verify` に秘密情報を出すコマンドを渡す（出力が次のプロンプトに入る）
- 普段のブランチで `--commit` を使う（既定では `dogfood/` 以外のブランチで起動を拒否される。接頭辞は `config.toml` の `[git] commit_branch_prefixes` で変えられるが、ドッグフーディングでは `dogfood/<slug>` の worktree を使う）
