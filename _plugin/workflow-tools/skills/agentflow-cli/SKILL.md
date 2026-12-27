---
name: agentflow-cli
description: 任意のリポジトリで `agentflow-workflows` CLI（旧名 `agentflow`）を使い、コーディングエージェント（Claude・Codex・Cursor・Copilot・Cline・Antigravity）を別セッションで動かす方法を説明する。「agentflow で TODO を反復実行して」「この目標を別セッションのエージェントに最後まで進めさせたい」「タスクごとにモデルやエージェントを切り替えて自動で進めたい」と頼まれたとき、どのワークフロー（minimal_agent・todo_runner・todo_detail_runner）を選ぶか迷うとき、agentflow の実行が途中で止まった理由や過去の実行記録を調べるときに使う。agentflow 自体の改善・ドッグフーディング・ワークフローやコアの追加は対象外。
# 前提条件: `agentflow-workflows` コマンドが PATH 上にあり、config.toml が用意済みであること（アンブレラのルートで `uv tool install --editable "workflow/agentflow-workflows[claude]"`）。このスキルはインストール・設定の作成は一切行わない
# API キーの要否は使うコアによって違うので requires_env は none（ログイン認証で動くコアもある）
# このスキルの設計意図は同階層の README.md 参照（人間のメンテナ向け）
meta:
  tag: []
  requires_repo_tools: agentflow-workflows
  requires_env: none
  dependencies: none
  requires_install: uv tool install --editable "workflow/agentflow-workflows[claude]"
  requires_hooks: none
  requires_skills: none
  status: experimental
  description: agentflow-workflows CLI のワークフロー選択・安全な起動・結果の読み方
  version: 1.3.5
---

# agentflow-workflows CLI の使い方

`agentflow-workflows` は、目標を渡すとコーディングエージェントを**毎回新しいセッション**で呼び出し、`todo.json` の全タスクが終わるまで繰り返す CLI。エージェントは会話の文脈を引き継がず、目標と作業フォルダのファイルだけを頼りに動く。

オプションの正本は `agentflow-workflows <workflow> --help`。このスキルには転記しない。

## 使うかどうか

- **使わない**: 今の会話で済む作業。自分で直すほうが速く、追加の課金も無い
- **使う**: 別セッションで長く反復させたい、別のモデルやエージェントに任せたい、ユーザーが agentflow を名指しした
- **向く**: 仕様（共通関数の形・置き換える箇所の表など）まで目標文に書き切れる、機械的な書き換え。エージェントは会話を知らないので、判断の余地が大きい目標ほど結果がぶれる
- **向かない**: シェルの実行が要る目標。反復ワークフローのエージェントには、ファイルの読み書きと検索だけをさせる。テストの実行は `--verify` でアプリ側に任せる

## 前提条件

次の 2 つを順に確かめる。どちらも API を呼ばない。

1. `agentflow-workflows list` — コマンドと、使えるワークフロー。設定が無くても動く。コマンドが無く、古い `agentflow` だけがあるか、`agentflow` が import エラーで落ちるなら、名前が変わる前（0.2.x）のインストール。`uv tool uninstall agentflow` と入れ直しが要るとユーザーに伝え、自分では実行しない
2. `agentflow-workflows <workflow> --help` — 設定の有無。`config.toml` が無いと、探した場所を表示して失敗する。`config.toml` に `[workflows.<workflow>]` が無いときも失敗する（使わないワークフローのテーブルは無くてよい）。使えるモデルのエイリアスもここに出る

起動すると（`--help` では検査しない）、選んだモデルのコアの SDK が入っているかを確かめ、足りなければ入れ直しのコマンドを表示して終了コード 1 で止まる。`skill-tools tools install agentflow-workflows` で入れ直すと extra が `[claude]` だけに戻ることがあるので、codex などのコアで止まったらこれを疑う。表示されたコマンドをユーザーに伝え、自分では実行しない。

足りなければ、自分でインストールや設定の作成をせず、[agentflow-workflows/AGENTS.md](https://github.com/fdshg693/AI-workflow/blob/main/agentflow-workflows/AGENTS.md) の「セットアップ」「他のリポジトリで使う」と [config.example.toml](https://github.com/fdshg693/AI-workflow/blob/main/agentflow-workflows/config.example.toml) をユーザーに案内して止まる。必要な API キーやログインは、選んだモデルのコアによって違う。

## ワークフローを選ぶ

| やりたいこと                                                   | ワークフロー         |
| -------------------------------------------------------------- | -------------------- |
| 設定・認証の動作確認。読み取り専用で 1 回だけ聞く              | `minimal_agent`      |
| 目標を分割し、同じモデルで 1 件ずつ進める                      | `todo_runner`        |
| タスクごとにモデルを変える、大きいタスクを途中でさらに分割する | `todo_detail_runner` |

反復させるなら、まず `todo_runner`。タスクごとの分割やモデル指定が要ると分かっているときだけ `todo_detail_runner` にする。`list` に出る `auto_refactor` は、AI リポジトリ（アンブレラ）のコード専用。ほかのリポジトリでは使わない。

`todo_detail_runner` では、plan がタスクに付けた `model` が `components.<c>.model` より優先される。plan が全タスクに付けると、execute 用に設定したモデルは使われない（plan には「変える理由があるときだけ付ける」と伝えてあるが、守られるとは限らない）。`runs show` は、設定と違うモデルで動いた反復を冒頭の「注意:」で知らせる。execute のモデルを固定したいなら、目標文で「タスクに model を付けない」と指示する。

## 起動する前に決める

API の課金を伴い、ファイルを書き換える。次をユーザーと確かめてから起動する。依頼で決まっている項目は聞き直さない。

- **目標**: エージェントは今の会話を知らない。対象ファイル・完了の条件・触ってはいけないものまで、1 つの文章で伝わるように書く
  - 移動・分割では、後始末も名前で挙げる。移動元から消すもの（使わなくなる import・ヘルパー）と、残る側に足すもの（要る import）の両方。書かないと、消し忘れや import の漏れが最後の検証まで残りやすい。`--verify` を使うと決めたなら `--fix-final-verify` も付けると、残った失敗を直す反復が 1 回足される（どちらも下の条件を確かめてから）
- **作業フォルダ**（`--workdir`）: 既存のコードを直させるなら明示する。省略すると cwd の下の新しいフォルダで動く。未コミットの変更があれば、先にユーザーに伝える
- **モデル**（`--model`）: `--help` に出るエイリアスから選ぶ。`sonnet[1m]` のような括弧付きは引用符で囲む
  - どのコア・モデルから試すか迷ったら、実測の比較 [model-comparison.md](https://github.com/fdshg693/AI-workflow/blob/main/agentflow-workflows/dogfood/model-comparison.md) と、モデルの役割・ID の正本 [models.yaml](https://github.com/fdshg693/AI/blob/main/registry/models.yaml) を見る
  - Copilot CLI のコア（`copilot_cli`）のエージェントには検索ツールが無く（読めるのはファイル・フォルダの一覧と中身だけ）、Claude 系のモデルは新しいフォルダを作れない（GPT 系は作れる）。Claude 系で新しいフォルダが要る目標なら、別のコアのエイリアスを選ぶか、既存のフォルダに置くよう目標文に書く
- **上限**: 反復回数は `--max-iterations`、1 回あたりの上限は `config.toml`。初めての目標は反復を少なくして試す
  - 最悪の費用を「反復回数 × 1 回の金額の上限」で示せるのは、金額で止められる claude と、単価のあるプロバイダを使う cline（`max_cost_usd` を設定したとき）だけ。ほかのコアと ClinePass は金額では止まらないので、「反復回数 × `max_total_tokens`」を使用量の上限として示し、金額は見積もれないと伝える
  - 実行全体に歯止めを付けるなら `--max-total-cost-usd` か `--max-total-minutes`（0.3.34 以降。todo 系の 2 つ）。どちらも次の反復を始める前に判定し、動いている呼び出しは途中で止めない
    - 費用の上限は claude だけ。使った額に 1 回の上限（`max_budget_usd`）を足して超えるなら止まるので、実際に使えるのは指定した額より 1 回分ほど少ない。1 回の上限より小さい額と、claude 以外のモデルを使いうる設定（`todo_detail_runner` は `allowed_models` も見る）では起動しない
    - 時間の上限はどのコアでも使える。金額で止められないコアではこちらを付ける。端末のスリープ中も数える
  - 反復の数はモデルのタスクの分け方で大きく変わる。1 反復で 1 タスクなので、細かく分けるモデル（haiku など）ほど増える（同種の課題で sonnet は 2 反復、haiku は 7 タスクに分けて 4 反復の上限で止まった例がある）。足りなければ続きから再開できるので（下の「結果を読む」）、最初から大きくしない

作業フォルダに `todo.json` が残っていると、その続きから始まる。全タスクが `done` なら、**新しい目標を渡しても何もせず終了コード 0 で終わる**。続きのつもりが無ければ別の作業フォルダを使うか、ユーザーに確認して `todo.json` と `NEXT.md` を退避する。

## 起動する

```sh
agentflow-workflows todo_runner "<目標>" --workdir <作業フォルダ> --model <エイリアス> --max-iterations 5
```

- 長くかかるので**バックグラウンドで実行**し、終了の通知を待つ。実行中は作業フォルダのファイルを編集しない
- 対象リポジトリの中で起動する。`--workdir` の相対パスは cwd が基準、設定とログの場所（`.agentflow/`）は cwd の Git ルートが基準になる
- 起動時に表示される設定・ログの場所と `run_id` を控える。`run_id` は後で記録を引くのに使う
- 結果だけ要るなら `--show final` を付ける（0.3.12 以降）。画面に出るのは各回の最後の応答と、反復の見出し・検証・終了の行だけになり、読む量が減る。終わるまで何も出ない時間が長いが、止まったわけではない。途中の発話とツール呼び出しは記録に残るので、後から `runs show <run_id> --iteration N --events` で読める
  - `minimal_agent` は途中経過を記録しない。途中も見たいなら既定の `--show tools` で動かす。`--show final` の標準出力は答えだけなので（設定の行と失敗の知らせは標準エラー）、ほかのコマンドやファイルへそのまま渡せる
- ツールが何を返したかも見たいなら `--show results` を付ける（0.3.24 以降。Claude 以外のコアの結果は 0.3.25 以降）。既定の表示に、ツールの結果（失敗かどうかと、500 文字までの 1 行）の行が増える。読む量が増えるので、ツールの失敗や、読めているはずのファイルを読めていない原因を調べるときだけ使う
  - 結果の行が無いツールもある: Cline と Antigravity の失敗は `[tool] ツール名: エラー` の行で出る（既定の表示と同じ）。Codex のサブエージェントの呼び出しは結果を持たない
  - 中身が出ないものもある: Codex のファイルの変更は状態（`completed` など）だけ、Antigravity のファイルの読み取りは行数とバイト数の要約だけ
  - 反復ワークフローでは、付け忘れても走らせ直さない。結果はどの `--show` でも記録され、`runs show <run_id> --iteration N --events` で読める。読んだファイルの一部が記録に残ることになる

### `--verify` と `--commit`

どちらも既定では無効。ユーザーが求めたとき、または下の条件を説明して了承を得たときだけ付ける。

- **`--verify "<コマンド>"`**: 各反復の後にアプリがコマンドを実行し、失敗の出力を次の反復へ渡す。**エージェントが書き換えたコードをユーザーの権限で実行する**ので、使い捨ての worktree で使う。出力はプロンプトに入るため、秘密情報を表示するコマンドは渡さない。シェルは通らないので `&&` やパイプは使えず、コマンドごとに `--verify` を分ける
  - lint は警告だけなら終了コードが 0 のことがあり、そのまま通ってしまう。CI が警告でも落とすリポジトリでは、警告でも失敗するオプションを付ける（Biome なら `biome lint --error-on-warnings`）
  - 作業フォルダの `todo.json`・`NEXT.md`・`RESULT.json` は、リポジトリ全体の lint・整形検査に掛かることがある（置き場所は変えられない）。検査の対象から外すか、`--verify` には対象を絞ったコマンドを渡す。Biome 2 なら `biome.json` の `files.includes` に `"!**/todo.json"`・`"!**/RESULT.json"` を足す。リポジトリの設定を変えるので、ユーザーに確認してから行う
  - `--require-verify` を付けると、最後の検証が失敗したまま全タスクが完了したときに終了コードが 1 になる。スクリプトから起動して終了コードで判定するなら付ける
  - `--fix-final-verify`（`todo_runner`・`todo_detail_runner`）を付けると、全タスクが完了した時点で最後の検証が失敗していれば、検証の失敗を直すだけの反復を 1 回だけ足す。`--max-iterations` に余りが無いと足さないので、タスク数より 1 つ以上多めに取る。`--require-verify` と組み合わせられる
- **`--commit`**: 反復ごとに `git commit --no-verify` する。許可した接頭辞（既定 `dogfood/`、`config.toml` の `[git] commit_branch_prefixes` で変えられる）で始まるブランチで、未コミットの変更が無いときだけ起動できる。拒否されても、普段のブランチの名前を変えて通そうとしない。接頭辞の設定を変えるのはユーザーに確認してから

## 結果を読む

終了コードは 0 が完了、1 が中断か起動の失敗。反復ワークフローの理由は `stop_reason` で見分ける。

```sh
agentflow-workflows runs list
agentflow-workflows runs show <run_id>
agentflow-workflows runs show <run_id> --iteration N --events
```

`runs` も cwd の Git ルートからログを探すので、起動したリポジトリの中で実行する。ログのファイルを直接 grep しない。`minimal_agent` は `run_id` を持たないので、終了コードと画面の出力で判断する（失敗の知らせは標準エラーに出る）。

| `stop_reason`             | 次にすること                                                                                                                                                                                      |
| ------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `all_done`                | 差分を自分で読み、目標を満たすか確かめる                                                                                                                                                          |
| `max_iterations`          | 前進していれば、同じ目標と作業フォルダで起動し直すと続きから進む（下の「続きから再開する」）                                                                                                      |
| `max_cost`・`max_minutes` | 実行全体の費用・時間の上限。前進していれば、`max_iterations` と同じく続きから進められる。費用と時間は起動ごとに 0 から数えるので、続ける前に使った額をユーザーに伝える                            |
| `stagnant`                | 該当する反復を `--iteration N --events` で読む。目標が曖昧かタスクが大きすぎることが多い                                                                                                          |
| `agent_failed`            | `show` の OUTCOME と、その反復の結果を読む。1 回の上限・認証・タイムアウトを区別する。`result.json` の `error_kind` が `usage_limit` なら利用上限で、`retry_at` まで待って再開する（claude のみ） |
| `prepare_stopped`         | `todo_detail_runner` の `todo.json` が壊れているか、モデルの指定が不正。標準出力の理由を見る                                                                                                      |
| `commit_failed`・`error`  | 標準出力と `show` の `error` を読む                                                                                                                                                               |
| `cancelled`               | 途中の変更が作業フォルダに残っている。差分を確かめる                                                                                                                                              |

- `all_done` は、エージェントが全タスクを `done` にしたという意味で、**成果物が正しい保証ではない**。`--verify` が失敗したままでも `all_done`（`--require-verify` が無ければ終了コード 0）で終わる。そのときは標準出力と `show` に「警告: 最後の検証が失敗したまま…」が出る。`--fix-final-verify` の修正反復は `show` の OUTCOME に `（修正）` と出て、その回の検証が最後の検証になる
- `show` の VERIFY 列は、失敗なら失敗したコマンドと終了コードを出す。複数ファイルにまたがる変更では、途中の反復の失敗は普通（移動した後、import を付け替える前など）で、次の反復で直る。途中の失敗だけで中断や失敗の判断をせず、**最後の反復の VERIFY** を見る
- `show` の USED 列（0.2.33 以降）は、コアごとの単位（steps・items・iterations・turns）での「使用量/上限」。上限に近い反復が続くなら、タスクを小さく分けるか上限を見直す。claude は上限と数え方が違うので、使用量だけが出る
- 表の下の「ツールの失敗」（0.2.33 以降）は、成功した反復でも出る。多ければ、その反復を `--iteration N --events` で読む。`--iteration` の「記録なし」は、失敗が 0 件という意味ではない
- 原因を確かめずに上限だけを上げて再実行しない。再実行にも課金がかかるので、ユーザーに結果と費用を伝えてから決める
- 報告には、終了の理由・反復数・費用・変更したファイルを入れる。費用が空欄なら、0 ではなく取得できなかったと書く。ClinePass（cline）の `$0.0000` も同じで、無料という意味ではない
- モデルを選び直す判断に、合計トークンを使わない。大半がキャッシュの読み取りのことが多い。`show` の内訳（0.2.33 以降。新規の入力・キャッシュの読み取り・出力）で比べる。0.2.30 以前の agy の合計は、キャッシュの読み取りを含まない

### 続きから再開する

`max_iterations`・`max_cost`・`max_minutes` で止まると、残りのタスク数と再開の方法が表示される。`todo.json` と `NEXT.md` を残したまま、**同じ目標・同じ `--workdir`・同じモデル**で起動し直すと続きから始まる。`--max-iterations` は残りのタスクの分でよい。新しい実行は前の実行と結び付き、起動時と `show` の冒頭に「続き: <前の run_id>」と出る。
