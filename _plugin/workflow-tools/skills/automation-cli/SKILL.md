---
name: automation-cli
description: コマンドを決まった時刻や間隔で自動実行する `automation` CLI の使い方を説明する。Windows タスクスケジューラ・macOS LaunchAgent・Linux（WSL）の systemd タイマーに、1 つの YAML から登録する。「毎朝このスクリプトを動かして」「30 分ごとに実行したい」「定期ジョブが動いていないので調べて」「ジョブが失敗したら知らせてほしい」「定期実行を止めて」と頼まれたとき、`timer sync` で既存の登録が消えないかを確かめたいときに使う。GitHub の ISSUE をきっかけにコマンドを起動できるかの案内も含む。Claude Code の会話内の繰り返しやクラウドの定期実行、cron の直接の編集、automation 自体の改善は対象外。
# 前提条件: `automation` が PATH 上にあり、timer.yaml が用意済みであること（`skill-tools tools install automation`、`automation init`）。このスキルはインストール・設定の作成は一切行わない
# このスキルの設計意図は同階層の README.md 参照（人間のメンテナ向け）
meta:
  tag: []
  requires_repo_tools: automation
  requires_env: none
  dependencies: none
  requires_install: uv tool install --editable workflow/automation
  requires_hooks: none
  requires_skills: none
  status: experimental
  description: automation CLI でコマンドを定期実行し、登録の変化を確かめ、失敗を調べる
  version: 1.0.1
---

# automation CLI の使い方

`automation timer` は、YAML に書いたジョブを OS のスケジューラー（Windows タスクスケジューラ・macOS LaunchAgent・Linux の systemd --user）に登録し、起動ごとに結果と出力を残す CLI。

オプションの正本は `automation timer <コマンド> --help`。YAML の項目は、`automation init` が作る見本のコメントと [AGENTS.md](https://github.com/fdshg693/AI-workflow/blob/main/automation/AGENTS.md#時刻トリガーautomation-timer)。

## 最初に: YAML は端末に 1 つだけ

`timer sync` は、渡した YAML に**無い**ジョブの登録を端末から消す。リポジトリごとに YAML を作って同期すると、互いのジョブを消し合う。

- ジョブを足すときは、新しい YAML を作らず、端末で使っている YAML に書き足す
- 標準の場所は `~/.config/automation/timer.yaml`（`XDG_CONFIG_HOME` があれば `$XDG_CONFIG_HOME/automation/`）。無ければ、AI の clone の `workflow/automation/config/timer.yaml` を使っていないかユーザーに聞く
- 試すだけのジョブを別の YAML に書くのはよい。その YAML では `timer run` だけを使い、`sync` しない

## 使うかどうか

- **使う**: この端末で、シェルを通さない 1 つのコマンドを、毎日・毎週・一定間隔で動かしたい。結果と出力の履歴や、失敗の知らせが欲しい
- **使わない**: 端末の電源が切れていても動かす必要がある処理。CI やクラウドの定期実行を使う
- **使わない**: 今の会話の中だけの繰り返し

## 前提条件

1. `automation --help` — コマンドがあるか
2. 使う `timer.yaml` があるか（上の「最初に」）

足りなければ、自分でインストールや設定の作成をせず、README の [別のリポジトリで使う](https://github.com/fdshg693/AI-workflow/blob/main/automation/README.md#別のリポジトリで使う) を案内して止まる。

## ジョブを足す

以下の `<YAML>` は `timer.yaml` のパス。設定は自動では探さないので、毎回渡す。

1. **YAML に書く。** 今あるジョブは消さない

   ```yaml
   jobs:
     - name: daily-report
       enabled: true
       command: ["/usr/bin/python3", "/home/me/report/run.py", "--quiet"]
       cwd: /home/me/report
       timeout_seconds: 600
       schedule: { type: daily, time: "09:00" } # weekly は days: [MON]、interval は minutes: 30
   ```

   - `command` はシェルを通らない。`&&`・パイプ・`~`・環境変数の展開は使えない。要るならスクリプトにして、`bash` や `pwsh` から起動する。Windows では `.cmd`・`.bat` を直接起動できない
   - 実行ファイルは絶対パスで書く。リポジトリの中の Python なら、その `.venv` の Python を指す。`.venv` が無く標準ライブラリだけで動くなら、`python -c "import sys; print(sys.executable)"` で出たものでよい（版の番号を含むパスは、Python を入れ替えると動かなくなる）
   - YAML・スクリプト・`cwd` は、消えない場所に置く。一時フォルダのものを登録しない
   - `cwd` を省くと YAML のあるフォルダになる。対象のリポジトリを明示する
   - `timeout_seconds` を省くと、固まったときに終わらない。付ける
   - 秘密情報を YAML に書かない。ジョブの出力はログにそのまま残る
   - macOS と Linux のスケジューラーは、PATH が `/usr/bin:/bin:/usr/sbin:/sbin` だけ。ジョブが中で `gh` や `uv` などを呼ぶなら、トップレベルの `extra_path` にそのフォルダを書く

2. **1 回動かす。** ジョブが本当に実行される。外に影響する処理（送信・課金・削除）なら、先にユーザーに確かめる

   ```sh
   automation timer run <YAML> daily-report
   automation timer history <YAML> daily-report
   ```

   終了コードはジョブのもの。設定か起動のエラーは 1、時間切れは 124。無効なジョブと名前の間違いは、「スキップしました」と出て **0** で終わる

3. **登録の変化を見せる。** `sync` の前に、必ず毎回行う

   ```sh
   automation timer sync <YAML> --dry-run
   ```

   出るのはジョブ名と操作だけなので、時刻とコマンドは YAML から補って、ユーザーに見せて了承を得る。`削除` があれば、どのジョブが止まるかを名前で伝える。覚えの無い削除があれば、`sync` せずに YAML が違わないかを調べる。Windows では、変えていないジョブも毎回「更新」と出る

4. **登録する。** 了承を得てから

   ```sh
   automation timer sync <YAML>
   automation timer list <YAML>
   ```

   `sync` は一部のジョブで失敗しても終了コード 0 で終わる。出力の「エラー」と `list` の状態で確かめる

## 変える・止める

- コマンド・引数・`cwd`・タイムアウト・`extra_path` は、YAML を書き換えれば次の起動から効く。時刻・間隔・有効と無効を変えたら、手順 3 と 4 をもう一度行う
- 止めるときは `enabled: false` にして同期する。YAML を消さない
- YAML の書き間違いは、そのジョブだけでなく**全ジョブ**を止める。書き換えたら `automation timer list <YAML>` で読めることを確かめる
- YAML や Python の環境を移したら、同期し直す

## 動いていないとき

1. `automation timer list <YAML>` — 登録されているか、最後の結果と最後の成功。「最後の成功」が手動だけなら、スケジューラーからは成功していない
2. `automation timer history <YAML> <ジョブ名>` — 各回の結果とログの場所。ログを読む
3. 手動では成功し、スケジューラーからは失敗するなら、PATH を疑う（`extra_path`）
4. 記録が無い回は、起動していないか、YAML を読めなかった。起動する条件は OS で違う（Windows は、ログオン中で AC 電源のときだけ動き、逃した回は繰り越さない）。条件と OS 側の調べ方は README の [Windows](https://github.com/fdshg693/AI-workflow/blob/main/automation/README.md#windows-で登録する)・[macOS](https://github.com/fdshg693/AI-workflow/blob/main/automation/README.md#macos-の復旧)・[Linux](https://github.com/fdshg693/AI-workflow/blob/main/automation/README.md#linux-の復旧)

失敗したときと直ったときに知らせるには、トップレベルの `on_change` に通知のコマンドを書く（[失敗と復旧を知らせる](https://github.com/fdshg693/AI-workflow/blob/main/automation/README.md#失敗と復旧を知らせる)）。

## ISSUE をきっかけに動かす

`automation issue` は、GitHub の ISSUE に決めたラベルが付くと、許可した人が付けたものだけを対象に、設定したコマンドを 1 回起動する。GitHub には書き込まない。監視そのものは `timer` のジョブとして動かす。何が起動され、何が飛ばされるかは、`automation issue poll --dry-run --config <github-issue.yaml>` で起動も課金もせずに下見できる。設定は [README の ISSUE トリガー](https://github.com/fdshg693/AI-workflow/blob/main/automation/README.md#issue-トリガー)。
