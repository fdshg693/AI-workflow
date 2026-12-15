---
name: agentflow-cli
description: 任意のリポジトリで `agentflow` CLI を使い、コーディングエージェント（Claude・Codex・Cursor・Copilot・Cline・Antigravity）を別セッションで動かす方法を説明する。「agentflow で TODO を反復実行して」「この目標を別セッションのエージェントに最後まで進めさせたい」「タスクごとにモデルやエージェントを切り替えて自動で進めたい」と頼まれたとき、どのワークフロー（minimal_agent・todo_runner・todo_detail_runner）を選ぶか迷うとき、agentflow の実行が途中で止まった理由や過去の実行記録を調べるときに使う。agentflow 自体の改善・ドッグフーディング・ワークフローやコアの追加は対象外。
# 前提条件: `agentflow` コマンドが PATH 上にあり、config.toml が用意済みであること（アンブレラのルートで `uv tool install --editable "workflow/agentflow[claude]"`）。このスキルはインストール・設定の作成は一切行わない
# API キーの要否は使うコアによって違うので requires_env は none（ログイン認証で動くコアもある）
# このスキルの設計意図は同階層の README.md 参照（人間のメンテナ向け）
meta:
  tag: []
  requires_repo_tools: agentflow
  requires_env: none
  dependencies: none
  requires_install: uv tool install --editable "workflow/agentflow[claude]"
  requires_hooks: none
  requires_skills: none
  status: experimental
  description: agentflow CLI のワークフロー選択・安全な起動・結果の読み方
  version: 1.0.0
---

# agentflow CLI の使い方

`agentflow` は、目標を渡すとコーディングエージェントを**毎回新しいセッション**で呼び出し、`todo.json` の全タスクが終わるまで繰り返す CLI。エージェントは会話の文脈を引き継がず、目標と作業フォルダのファイルだけを頼りに動く。

オプションの正本は `agentflow <workflow> --help`。このスキルには転記しない。

## 使うかどうか

- **使わない**: 今の会話で済む作業。自分で直すほうが速く、追加の課金も無い
- **使う**: 別セッションで長く反復させたい、別のモデルやエージェントに任せたい、ユーザーが agentflow を名指しした
- **向かない**: シェルの実行が要る目標。反復ワークフローのエージェントには、ファイルの読み書きと検索だけをさせる。テストの実行は `--verify` でアプリ側に任せる

## 前提条件

次の 2 つを順に確かめる。どちらも API を呼ばない。

1. `agentflow list` — コマンドの有無。設定が無くても動く
2. `agentflow <workflow> --help` — 設定の有無。`config.toml` が無いと、探した場所を表示して失敗する。使えるモデルのエイリアスもここに出る

足りなければ、自分でインストールや設定の作成をせず、[agentflow/AGENTS.md](https://github.com/fdshg693/AI-workflow/blob/main/agentflow/AGENTS.md) の「セットアップ」「他のリポジトリで使う」と [config.example.toml](https://github.com/fdshg693/AI-workflow/blob/main/agentflow/config.example.toml) をユーザーに案内して止まる。必要な API キーやログインは、選んだモデルのコアによって違う。

## ワークフローを選ぶ

| やりたいこと                                                   | ワークフロー         |
| -------------------------------------------------------------- | -------------------- |
| 設定・認証の動作確認。読み取り専用で 1 回だけ聞く              | `minimal_agent`      |
| 目標を分割し、同じモデルで 1 件ずつ進める                      | `todo_runner`        |
| タスクごとにモデルを変える、大きいタスクを途中でさらに分割する | `todo_detail_runner` |

反復させるなら、まず `todo_runner`。タスクごとの分割やモデル指定が要ると分かっているときだけ `todo_detail_runner` にする。

## 起動する前に決める

API の課金を伴い、ファイルを書き換える。次をユーザーと確かめてから起動する。依頼で決まっている項目は聞き直さない。

- **目標**: エージェントは今の会話を知らない。対象ファイル・完了の条件・触ってはいけないものまで、1 つの文章で伝わるように書く
- **作業フォルダ**（`--workdir`）: 既存のコードを直させるなら明示する。省略すると cwd の下の新しいフォルダで動く。未コミットの変更があれば、先にユーザーに伝える
- **モデル**（`--model`）: `--help` に出るエイリアスから選ぶ。`sonnet[1m]` のような括弧付きは引用符で囲む
- **上限**: 反復回数は `--max-iterations`、1 回あたりの上限は `config.toml`。最悪の費用は「反復回数 × 1 回の上限」になる。初めての目標は反復を少なくして試す

作業フォルダに `todo.json` が残っていると、その続きから始まる。全タスクが `done` なら、**新しい目標を渡しても何もせず終了コード 0 で終わる**。続きのつもりが無ければ別の作業フォルダを使うか、ユーザーに確認して `todo.json` と `NEXT.md` を退避する。

## 起動する

```sh
agentflow todo_runner "<目標>" --workdir <作業フォルダ> --model <エイリアス> --max-iterations 5
```

- 長くかかるので**バックグラウンドで実行**し、終了の通知を待つ。実行中は作業フォルダのファイルを編集しない
- 対象リポジトリの中で起動する。`--workdir` の相対パスは cwd が基準、設定とログの場所（`.agentflow/`）は cwd の Git ルートが基準になる
- 起動時に表示される設定・ログの場所と `run_id` を控える。`run_id` は後で記録を引くのに使う

### `--verify` と `--commit`

どちらも既定では無効。ユーザーが求めたとき、または下の条件を説明して了承を得たときだけ付ける。

- **`--verify "<コマンド>"`**: 各反復の後にアプリがコマンドを実行し、失敗の出力を次の反復へ渡す。**エージェントが書き換えたコードをユーザーの権限で実行する**ので、使い捨ての worktree で使う。出力はプロンプトに入るため、秘密情報を表示するコマンドは渡さない。シェルは通らないので `&&` やパイプは使えず、コマンドごとに `--verify` を分ける
- **`--commit`**: 反復ごとに `git commit --no-verify` する。`dogfood/` で始まるブランチで、未コミットの変更が無いときだけ起動できる。拒否されても、普段のブランチの名前を変えて通そうとしない

## 結果を読む

終了コードは 0 が完了、1 が中断か起動の失敗。反復ワークフローの理由は `stop_reason` で見分ける。

```sh
agentflow runs list
agentflow runs show <run_id>
agentflow runs show <run_id> --iteration N --events
```

`runs` も cwd の Git ルートからログを探すので、起動したリポジトリの中で実行する。ログのファイルを直接 grep しない。`minimal_agent` は `run_id` を持たないので、標準出力で判断する。

| `stop_reason`            | 次にすること                                                                                 |
| ------------------------ | -------------------------------------------------------------------------------------------- |
| `all_done`               | 差分を自分で読み、目標を満たすか確かめる                                                     |
| `max_iterations`         | 前進していれば、同じ目標と作業フォルダで起動し直すと続きから進む                             |
| `stagnant`               | 該当する反復を `--iteration N --events` で読む。目標が曖昧かタスクが大きすぎることが多い     |
| `agent_failed`           | `show` の OUTCOME と、その反復の結果を読む。1 回の上限・認証・タイムアウトを区別する         |
| `prepare_stopped`        | `todo_detail_runner` の `todo.json` が壊れているか、モデルの指定が不正。標準出力の理由を見る |
| `commit_failed`・`error` | 標準出力と `show` の `error` を読む                                                          |
| `cancelled`              | 途中の変更が作業フォルダに残っている。差分を確かめる                                         |

- `all_done` は、エージェントが全タスクを `done` にしたという意味で、**成果物が正しい保証ではない**。`--verify` が失敗したままでも `all_done` で終わる。VERIFY 列も見る
- 原因を確かめずに上限だけを上げて再実行しない。再実行にも課金がかかるので、ユーザーに結果と費用を伝えてから決める
- 報告には、終了の理由・反復数・費用・変更したファイルを入れる。費用が空欄なら、0 ではなく取得できなかったと書く
