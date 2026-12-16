# todo_runner — todo.json / NEXT.md 駆動の自律実行ループ

エージェントの記憶を「システムプロンプト + 目標 + NEXT.md + todo.json 等の実ファイル」だけに限定し、TODO が全完了するまで **1 呼び出し = 1 タスク** で新規セッションを繰り返す（コアの `run()` は常に新規セッション。resume しない）。セットアップは親の [`../../AGENTS.md`](../../../../AGENTS.md)。分割・detail モードが要る変種は [`../todo_detail_runner/AGENTS.md`](../todo_detail_runner/AGENTS.md)。

## コンポーネント

| 名前     | 役割                                                | 設定                                        |
| -------- | --------------------------------------------------- | ------------------------------------------- |
| `worker` | 1 タスクを進め、`todo.json` と `NEXT.md` を更新する | `[workflows.todo_runner.components.worker]` |

モデルは全反復で同じ。優先順は `--model` → `components.worker.model` → `models.default`。`todo_detail_runner` と違い、`todo.json` はエージェントが直接編集する（保護しない）。

## ファイル

- `todo_runner.py` — エントリ。プロンプト、各回の準備、完了数による前進判定を担当する。反復実行と中断は `common/loop.py`、TODO の読み込み・完了判定と引継ぎの読み取り・消去は `common/todo.py` と `common/handoff.py` を使う
- `test_todo_runner.py` — FakeCore で完了・停滞・異常終了・反復上限・`--max-turns` を確かめる
- `todo.json.example` — `{"tasks": [{"id", "title", "status"}]}` の見本。実行時の実体は `--workdir` 側

作業ディレクトリに実行中生成されるもの:

- `todo.json` — エージェントが作成・更新する。status は `pending` / `in_progress` / `done`
- `NEXT.md` — 1 タスク完了時の引継ぎ。次の反復の開始時にアプリが読んでプロンプトに入れ、空にする

## 仕組み

1. エージェントは目標をタスク分割して `todo.json` を作成する。
2. 1 回の呼び出しでは未完了のうち **id 最小の 1 件**だけを完了させ、`NEXT.md` に引継ぎを書いて終了する。
3. アプリは終了ごとに `todo.json` を検査し、全 `done` でなければ新規セッションで再呼び出しする。
4. 全タスク `done` で exit 0（反復の後に判定するので、上限の回に最後のタスクを終えても exit 0）。status が `success` 以外なら即中断。完了数が増えない連続回数が `--max-stagnant`、呼び出し回数が `--max-iterations` に達したら中断（exit 1）。

プロンプトにはツール名を書かず、「作業ディレクトリ内のファイルの読み取り・検索・作成・編集だけ。シェルは使わない」と中立に書く。コアは `capabilities.tool_guidance` で 1〜2 行を足せる。作業ディレクトリの絶対パスを明示し、それで始まらない `/` 始まりのパスや相対パスを禁じている。

### Claude での実測（旧 claude-wrapper、2026-07-19）

- Haiku は `cwd` を絶対パスへ解決できず `/work/...` へ迷走し、作業ディレクトリ外へ書き込んで「完了」と誤報することがあった。上の絶対パスの指示はその対策
- 対策後、4 タスクの俳句作成目標を 4 反復（各 8〜11 ターン、計約 $0.18）で完走

## 実行

```sh
agentflow todo_runner "達成したい目標" --workdir <作業ディレクトリ> [--model <エイリアス>]
```

主なオプション（旧 claude-wrapper と互換）: `--max-iterations` / `--max-stagnant`（既定は `[workflows.todo_runner]`）、`--max-turns`（`limits.claude.max_turns` だけを上書きする。ほかのコアの上限は単位が違うので効かない）、`--workdir`（既定 `./todo_workspace`、CWD 基準）。シェルでは `sonnet[1m]` のような括弧付きエイリアスを引用すること。実行結果はログディレクトリ（既定 `<project_root>/.agentflow/logs/`。[設定とログの場所](../../../../AGENTS.md#設定とログの場所)）の `agent.jsonl` に 1 呼び出し 1 行で記録する。

`--commit` を付けると各反復の差分を `git commit --no-verify` する（許可した接頭辞のブランチ。既定は `dogfood/` で始まるもので、`config.toml` の `[git] commit_branch_prefixes` で変えられる。開始時に state ファイル以外の差分が無いときだけ。`todo.json` / `NEXT.md` はコミットしない）。詳細は [`../../AGENTS.md`](../../../../AGENTS.md#反復ごとのコミット--commit)。

`--verify "<コマンド>"`（複数回指定可）を付けると、各反復の後でアプリが workdir でコマンドを順に実行し（シェルなし、コマンドごとの上限は `--verify-timeout` 秒・既定 600）、失敗したら出力の末尾を次の反復のプロンプトに足す。実行は止めない。最後の検証が失敗したまま全完了したら警告を出し、`--require-verify` ならそのとき終了コードを 1 にする。`--fix-final-verify` を付けると、反復の中で全完了した時点で検証が失敗していれば、`--max-iterations` の残りから「検証の失敗を直すことだけ」をする反復を 1 回足す（`todo.json` は書き込み禁止、モデルは `worker`。プロンプトは `todo_runner.py` の `build_fix_prompt`）。コマンドの一覧と「テストの実行・確認だけのタスクは作らない」はシステムプロンプトの末尾でも伝える（`--verify` が無ければ足さない）。検証コマンドはエージェントが書き換えたコードを実行しうるので、使い捨ての worktree で使う。詳細は [`../../AGENTS.md`](../../../../AGENTS.md#反復ごとの検証--verify)。
