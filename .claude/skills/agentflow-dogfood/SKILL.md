---
name: agentflow-dogfood
# 前提: アンブレラ（fdshg693/AI）の workflow/ をメインのチェックアウトとして開いていること。worktree の中からは動かない。
#   agentflow/config.toml と agentflow/.env（メインのチェックアウトのもの。dogfood.py が --config と環境変数で渡す）で claude コアが動くこと。課金を伴う
# 依存スキル: committing（取り込み）、agent-logs-cli・claude-logs-investigate（セッションの全文）、systematic-debugging（失敗の切り分け）
#   どれも workflow/.links.yaml の Junction で見える
# registry/ai-tools.yaml には載せない（このリポジトリ専用）
description: Runs one dogfooding cycle of workflow/agentflow — has todo_runner (Claude sonnet by default) fix a small task from agentflow/dogfood/backlog.md in a throwaway dogfood/<slug> git worktree with per-iteration commits and verification, then reads the run record by run_id, writes findings about the workflow itself, and cleans up. Use when the user asks to dogfood agentflow (formerly wrapper), try todo_runner on a real task in this repository, evaluate a dogfood run, write agentflow findings, or clean up dogfood worktrees.
meta:
  tag: []
  description: no description
  version: 1.0.4
---

# agentflow のドッグフーディング

`todo_runner` にこのリポジトリのコードを直させ、成果物よりも**ワークフローに足りないもの**（findings）を集める。1 サイクルは下の 7 手順。手順の分かりにくさ自体も findings に書く。

パスの約束: `<S>` = `${CLAUDE_SKILL_DIR}/scripts/dogfood.py`、`<W>` = メインのチェックアウトの `workflow/`、`<U>` = アンブレラ。実行記録は `<W>/agentflow/logs/` に残り、`uv run --project <U> python -m agentflow.runs <list|show ...> --log-dir <W>/agentflow/logs` で引く（下では `runs` と略す。`start` の出力にもそのまま出る）。

## 1. ネタを選ぶ

`<W>/agentflow/dogfood/backlog.md` から 1 つ選び、ユーザーに対象ネタと課金（1 実行の目安 $1 以内。sonnet の単価からの見込みで要再測定）を確認する。粒度と目標の書き方は [references/task-ideas.md](references/task-ideas.md)。大きいネタは分けて backlog に戻す。

worktree は `--base HEAD` から作るので、試したい変更（スキルや agentflow の直し）がメインのチェックアウトにコミット済みか先に確かめる。

## 2. 起動する

```sh
python <S> start --slug <slug> --goal "<目標>" --verify-preset <preset> [--verify "<cmd>"]... [-- <todo_runner の引数>]
```

- Bash の**バックグラウンド実行**で起動する（終わるまで戻らない。完了の通知を待つ）
- `--verify-preset`: agentflow を直すなら `agentflow`、`automation` / `issue-to-pr` を直すならその名前、文書だけなら `none`。プリセットの中身はスクリプトの `verify_commands`
- 既定は `--model sonnet --max-iterations 6`。モデルはアンブレラの `registry/models.yaml`（SSOT）の daily に合わせている。`--max-turns` などは `--` の後に書く
- todo_runner は worktree のコード（`PYTHONPATH=<worktree>/agentflow/src` の `python -m`）で動く。設定と `.env` はメインのチェックアウトの `agentflow/config.toml`・`.env`、ログは `<W>/agentflow/logs/`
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

`<W>/agentflow/dogfood/findings/<run_id>.md` に [references/findings-template.md](references/findings-template.md) の形で書く。1 サイクルで実行を複数回したら実行ごとに 1 ファイル。モデルは `runs show` の実 ID（エイリアスではなく）と、そのときの `registry/models.yaml` の `reviewed_at` を必ず書く（モデルが変わったあとに結論を読み直せるように）。分類:

| 分類               | 入れるもの                                                                     |
| ------------------ | ------------------------------------------------------------------------------ |
| ワークフローの欠陥 | ループ・前進判定・中断・コミット・検証の振る舞いがおかしい                     |
| プロンプト         | 指示が足りない・曖昧で、エージェントが迷った（パスの迷走、todo.json の書き方） |
| 共通層・コア       | `common/` やコアの不具合・上限・権限                                           |
| 記録・観測の不足   | 評価に要る情報が `runs`・記録から取れなかった                                  |
| 課題の選び方       | ネタが難しすぎた・目標が曖昧だった（backlog やこのスキルの直し）               |

## 5. 取り込むか捨てる

squash した差分（`git diff <base>..dogfood/<slug>`）をユーザーに見せ、取り込むと言われたときだけ取り込む。

- `git -C <W> merge --squash dogfood/<slug>` のあと、committing スキルでメインのブランチにコミットする（lefthook あり、`--no-verify` は使わない）。本文に `Dogfood-Run: <run_id>` を入れる
- `todo.json` / `NEXT.md` はコミットに含まれていない（state ファイルは除外されている）
- 捨てる場合も findings は残す

## 6. 片付ける

```sh
python <S> cleanup --slug <slug>
```

ブランチ上の `Run-Id` と、worktree を workdir にした実行のすべてに findings があるか確かめてから、worktree とブランチを消す。findings の欠けや未コミットの変更（キャンセルした回）があると止まる。中身を確かめて、捨ててよいとユーザーが言ったときだけ `--force`。一覧は `python <S> list`。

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
