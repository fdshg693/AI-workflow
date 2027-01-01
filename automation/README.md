# automation

トリガーを契機に、設定したコマンドを共通ランナーで実行する。現在のトリガーは時刻（`automation timer`）と GitHub ISSUE（`automation issue`）。設計と設定項目は [AGENTS.md](AGENTS.md) を参照する。

`automation timer sync` は YAML の有効ジョブを Windows タスクスケジューラの `\Automation\<name>`、macOS のログインユーザーの LaunchAgent、Linux（WSL を含む）の systemd のユーザーインスタンス（`systemctl --user`）のタイマーに登録する。無効化したジョブや YAML から外したジョブは次の同期で登録解除される。**同期に使う YAML は、端末に 1 つだけにする。** リポジトリごとに YAML を作って同期すると、互いのジョブの登録を消し合う。スケジューラーは `automation timer run` を通して設定を読み直し、対象ジョブを一度実行する。

## 別のリポジトリで使う

一度だけ入れると、どのフォルダでも `automation` で動く。次は、どのフォルダで実行してもよい（`skill-tools` が、設定にある AI の clone から入れる）。

```sh
skill-tools tools install automation
automation init          # ~/.config/automation/timer.yaml を見本から作る
```

- `skill-tools` が無ければ、AI の clone（`workflow/` を含むアンブレラ）のルートで `uv tool install --editable workflow/automation` を実行しても同じ。使い方のスキルは `skill-tools skills install automation-cli` で入る。
- 設定は自動では探さない。どのコマンドにも YAML のパスを渡す。違う YAML を拾って同期すると、動いているジョブの登録が消えるため。
- `init` は見本を写すだけで、登録はしない。既に `timer.yaml` があれば、上書きせずに止まる。`automation init <フォルダ>` で置き場所を選べる。`XDG_CONFIG_HOME` があれば、`~/.config` の代わりにその下に作る。
- 見本のジョブはすべて無効。ジョブを書き、`automation timer run <YAML> <ジョブ名>` で 1 回動かし、`automation timer sync <YAML> --dry-run` で登録の変化を確かめてから `sync` する。
- 登録には、`sync` を実行した Python の場所が入る。アンブレラの `uv run` で登録した端末が、入れた `automation` に乗り換えるには、同じ YAML で一度 `automation timer sync` し直す。以後は両方から同期しない。
- コードは clone のものをそのまま使うので、clone は消さない。この README の `uv run --locked automation …` は、`automation …` に読み替える。

### スケジューラーからの PATH を補う

macOS と Linux のスケジューラーから起動すると、PATH は `/usr/bin:/bin:/usr/sbin:/sbin` だけになる。`~/.local/bin` や Homebrew のコマンド（`gh`・`docker` など）を、ジョブやその子プロセスが使うなら、YAML のトップレベルに書く。

```yaml
extra_path:
  - ~/.local/bin
  - /opt/homebrew/bin
```

- 全ジョブと `on_change` の PATH の先頭に加わる。手動の `timer run` でも同じ。
- 書けるのは絶対パスか `~/` で始まるパス。1 要素に 1 フォルダ。無いフォルダを書いてもエラーにならない。
- 起動のたびに読むので、書き換えても再同期は要らない。

## 設定と手動実行

アンブレラのルートで `uv sync --locked` を実行し、初回は [timer.example.yaml](config/timer.example.yaml) を `config/timer.yaml` にコピーする（端末に `~/.config/automation/timer.yaml` が既にあれば、作らずにそれを使う）。設定例のジョブを使う場合は、実行ファイルなどのパスを編集して対象だけを有効にする。

```powershell
$jobs = 'workflow/automation/config/timer.yaml'
uv run --locked automation timer run $jobs example-daily-job
uv run --locked automation timer run $jobs example-trigger-arguments
```

`example-daily-job` は固定の引数列を実行する。`example-trigger-arguments` は `{trigger: job_name}` と `{trigger: started_at}` を別々の引数に渡す。時刻は起動時点の UTC を ISO 8601 形式で渡す。`cwd` の既定値は YAML のあるディレクトリ。相対 `cwd` もそこを基準に解決する。

単体 clone では、ルートから `uv run --project automation automation …` を使い、`$jobs` の先頭の `workflow/` を外す。

## 実行の履歴を見る

`timer run` は、手動でもスケジューラーからでも、起動ごとに結果と出力を残す。

```sh
uv run --locked automation timer history "$jobs"                     # 全ジョブの新しい 20 件
uv run --locked automation timer history "$jobs" daily-report --limit 5
uv run --locked automation timer list "$jobs"                        # 最後の結果と、最後に成功した時刻
```

- 置き場所は YAML の `history_dir`、残す回数はジョブごとに `keep_runs`（既定 100）。`history_dir` を書かなければ、YAML と同じフォルダの `timer-history/`。ログにはジョブの出力がそのまま入る。
- 手動では成功し、スケジューラーからは PATH の違いなどで失敗することがある。`list` の「最後の成功」の起動元を確かめる。
- 「終了の記録なし」は、実行中か、強制終了や電源断で中断した回。
- 履歴を残す前の版で登録した Windows と Linux のジョブは、再同期するまでスケジューラーの起動も「手動」と記録される。macOS は再同期が要らない。
- 設定 YAML を読めない回は記録されない。終了コードは 1 で、理由は OS 側のログ（macOS は `~/Library/Logs/automation/`、Linux は journald）に出る。動かなかった回（電源オフなど）も記録されないので、「最後の成功」からの日数で気づく。

## 失敗と復旧を知らせる

YAML のトップレベルに `on_change` を書くと、ジョブが失敗に変わったときと、失敗から直ったときに、そのコマンドを 1 回起動する。全ジョブ共通で、失敗が続いている間は繰り返さない。条件と渡せる値は [AGENTS.md](AGENTS.md#状態が変わったときの起動on_change) を参照する。macOS で通知を出す例:

```yaml
on_change:
  command:
    - /usr/bin/osascript
    - -e
    - on run argv
    - -e
    - display notification (item 2 of argv) & " (終了コード " & (item 3 of argv) & ")" with title "automation timer" subtitle (item 1 of argv)
    - -e
    - end run
    - --
    - { trigger: job_name }
    - { trigger: event }
    - { trigger: exit_code }
```

- 書き足したら `automation timer list "$jobs"` で読めることを確かめる。`on_change` の書き間違いは設定全体のエラーになり、全ジョブが動かなくなる。再同期は要らない。
- 試すときは、必ず失敗するジョブ（例: `command: [/bin/sh, -c, "exit 3"]`）だけを書いた別の YAML に同じ `on_change` を入れ、`automation timer run` で起動する。その YAML で `sync` はしない（既存のジョブが消える）。2 回目からは失敗が続いている扱いになり、起動しない。
- macOS の通知が出ないときは、システム設定の「通知」で「スクリプトエディタ」の許可と、集中モードを確かめる。`osascript` は通知が表示されなくても成功で終わることがある。
- コマンドが失敗したら次の回で再送する。理由は `timer run` の標準エラー（スケジューラーからなら OS 側のログ）に出る。
- 手動の `timer run` でも知らせる。手動では成功し、スケジューラーからは失敗するジョブでは、`recovery` の後に次の回で `failure` がまた届く。
- 動かなかった回（電源オフなど）と、YAML を読めない回は知らせない。

## Windows で登録する

対象ジョブの実行とタスクの登録に必要な権限を持つユーザーで実行する。アンブレラのルートで上の `$jobs` を設定し、次の順に実行する。

```powershell
uv run --locked automation timer sync $jobs --dry-run
uv run --locked automation timer sync $jobs
uv run --locked automation timer list $jobs
```

- 登録には `schtasks` の既定の条件を使う。登録したユーザーがログオンしている間だけ動き、バッテリー駆動中は始まらず、電源オフやスリープで逃した回は後から実行しない。
- 条件は、タスクスケジューラの画面で `\Automation\<name>` を開くと確かめて変えられる。ただし、有効なジョブは `sync` のたびに上書きされ、変えた条件は元に戻る。

## macOS で登録する

対象ユーザーの GUI ログイン中に、そのユーザーで実行する。アンブレラのルートで次を実行する。

```sh
uv sync --locked
jobs=workflow/automation/config/timer.yaml
cp -n "${jobs%.yaml}.example.yaml" "$jobs"
# timer.yaml の実行パスとスケジュールを編集し、使うジョブを有効にする
uv run --locked automation timer sync "$jobs" --dry-run
uv run --locked automation timer sync "$jobs"
uv run --locked automation timer list "$jobs"
```

単体 clone のルートでは、`jobs=automation/config/timer.yaml` とし、`uv run --project automation automation timer …` で実行する。`sync --dry-run` で作成・更新・修復・削除の対象を確認してから同期する。`list` は登録済みの plist とロード状態、YAML から外れて次回削除される登録を表示する。別の YAML を使って同期すると、そこに含まれない既存ジョブが削除対象になる。

- plist は `~/Library/LaunchAgents/com.fdshg693.automation.timer.<hash>.plist` に置かれ、GUI ログインでロードされる。ログアウトや電源オフ中の実行は繰り越さない。
- スケジューラーは同期時の Python と YAML を絶対パスで参照する。環境を作り直したり、YAML を移動したりしたら、移動先から再同期する。`launchd` の標準 PATH は `/usr/bin:/bin:/usr/sbin:/sbin`。Homebrew などのツールには実行ファイルの絶対パスを指定するか、[`extra_path`](#スケジューラーからの-path-を補う) を書く。
- `daily` と `weekly` は macOS のローカル時刻で発火し、スリープ中に予定された回は復帰時にまとめて起動する。タイムゾーンの切り替わりや、夏時間の移行で欠落・重複する時刻の実行は保証しない。
- `interval` は 1〜71,582,788 分。初回ロード・再ロード時は指定周期が経過してから初回発火する。スリープ中や実行中の回は繰り越さない。変更のないロード済みジョブは再同期しても再ロードされない。
- 標準出力と標準エラーは `~/Library/Logs/automation/<label>.stdout.log` と `<label>.stderr.log` に保存される。登録解除後もログは残る。

### macOS の復旧

まず [`timer history`](#実行の履歴を見る) で、起動したかどうかと、その回の結果・ログを見る。記録が無いか、登録に問題がありそうなら、次に進む。

対象ジョブ名からラベルを求める。ここではジョブ名を `daily-report` としている。単体 clone では `uv run --locked` を `uv run --project automation` に置き換える。

```sh
domain="gui/$(id -u)"
label=$(uv run --locked python -c 'from automation.triggers.timer.backends.launchd import agent_label; import sys; print(agent_label(sys.argv[1]))' daily-report)
target="$domain/$label"
plist="$HOME/Library/LaunchAgents/$label.plist"
launchctl print "$target"
tail -n 50 "$HOME/Library/Logs/automation/$label.stderr.log"
tail -n 50 "$HOME/Library/Logs/automation/$label.stdout.log"
```

- `list` が「未ロード」を示す場合は、Python・YAML・実行ファイル・`cwd` の場所と対象ユーザーの権限を確認する。修正後に全ジョブを含む YAML で再同期する。`bootstrap` に失敗して残った plist も再同期でロードを試みる。
- `bootstrap` が I/O エラーを返したら、`launchctl print "$domain"` で GUI ドメイン、`launchctl print "$target"` の `path` で同名サービスの登録元、`ls -l "$plist"` で plist の所有者と権限、`launchctl print-disabled "$domain"` で無効化状態の順に確認する。外部から無効化されていた場合は、ユーザー・ラベル・登録元が対象の管理ジョブと一致することを確認し、`launchctl enable "$target"` を実行して再同期する。
- plist だけを手動で消してサービスが残った場合は、`launchctl print "$target"` で対象ユーザー・ラベル・登録元のパスを照合する。対象のサービスを確認できたら `launchctl bootout "$target"` で解除し、`launchctl print "$target"` で消えたことを確認してから再同期する。

## Linux で登録する

systemd のユーザーインスタンスが動いている環境で、対象ユーザーとして実行する。root では実行できない。`systemctl --user show -p Version` が `Version=…` を返せば使える。アンブレラのルートで次を実行する。

```sh
uv sync --locked
jobs=workflow/automation/config/timer.yaml
cp -n "${jobs%.yaml}.example.yaml" "$jobs"
# timer.yaml の実行パスとスケジュールを編集し、使うジョブを有効にする
uv run --locked automation timer sync "$jobs" --dry-run
uv run --locked automation timer sync "$jobs"
uv run --locked automation timer list "$jobs"
```

単体 clone のルートでは、`jobs=automation/config/timer.yaml` とし、`uv run --project automation automation timer …` で実行する。`sync --dry-run` で作成・更新・修復・削除の対象を確認してから同期する。別の YAML を使って同期すると、そこに含まれない既存ジョブが削除対象になる。

- 前提: WSL では `/etc/wsl.conf` の `[boot]` に `systemd=true` が要る（`wsl --install` で入れた Ubuntu は既定で有効）。ログインしていない間もタイマーを動かすには `loginctl enable-linger "$USER"` を実行する。linger はユーザーマネージャーをログインなしで起動・維持するだけで、WSL を起こし続けはしない。
- WSL では、WSL が動いている間だけ発火する。systemd のタイマーは WSL を起こし続けず、シェルや Windows から起動したプロセスが全部終わると、既定 15 秒（`.wslconfig` の `instanceIdleTimeout`）でディストリビューションが止まる。Windows の起動だけでは WSL は起動しない。
- ユニットは `~/.config/systemd/user/automation-timer-<hash>.service` と `.timer` に置かれる。`<hash>` はジョブ名の SHA-256。`sync` は `daemon-reload` のあと `.timer` を `enable --now` する。同期は `~/.local/state/automation/timer-sync.lock` で直列化し、1 件の失敗で止める。途中で残ったユニット（`.service` だけ、reload 前など）は次の同期で修復する。
- スケジューラーは同期時の Python と YAML を絶対パスで参照する。環境を作り直したり、YAML を移動したりしたら、移動先から再同期する。ユニットの PATH は `/usr/bin:/bin:/usr/sbin:/sbin`。mise や uv で入れたツールには実行ファイルの絶対パスを指定するか、[`extra_path`](#スケジューラーからの-path-を補う) を書く。
- `daily` と `weekly` はローカル時刻の `OnCalendar=` で発火し、`Persistent=true` を付ける。電源オフや WSL の停止で逃した回は、次にタイマーが起動したときに 1 回だけ実行する（何回逃しても 1 回）。新しく登録したジョブで過去の回を追い実行することはない。
- `interval` は 1 分以上。有効化から指定周期が経過して初回発火し、以後は前回の起動から周期ごとに発火する。更新・修復・WSL の再起動のたびに周期の起点がずれる。実行が周期より長いと回を重ねず、終了直後に 1 回起動する。停止中に逃した回は繰り越さない。
- 出力は journald に保存される（履歴のログにも同じ内容が残る）。`journalctl --user -u automation-timer-<hash>.service` で見る。

### Linux の復旧

まず [`timer history`](#実行の履歴を見る) で、起動したかどうかと、その回の結果・ログを見る。記録が無いか、登録に問題がありそうなら、次に進む。

対象ジョブ名からユニット名を求める。ここではジョブ名を `daily-report` としている。単体 clone では `uv run --locked` を `uv run --project automation` に置き換える。

```sh
unit=$(uv run --locked python -c 'from automation.triggers.timer.backends.systemd import unit_name; import sys; print(unit_name(sys.argv[1]))' daily-report)
systemctl --user status "$unit.timer" "$unit.service"
systemctl --user list-timers "$unit.timer"
systemctl --user show -p ExecMainStatus -p Result "$unit.service"
journalctl --user -u "$unit.service" -n 50
```

- `list` は、有効で待機中のタイマーを「ロード済み」、それ以外（`.timer` が無い・無効・reload 待ち）を「未ロード」と表示する。「未ロード」の場合は、Python・YAML・実行ファイル・`cwd` の場所を確認し、全ジョブを含む YAML で再同期する。
- `Failed to connect to bus` で止まる場合は、systemd が動いているか（WSL では `/etc/wsl.conf` の `systemd=true` と `wsl --shutdown` 後の再起動）、`XDG_RUNTIME_DIR` が `/run/user/<uid>` を指しているかを確認する。
- `.service` か `.timer` の片方だけが残っていて同期でも直らない場合は、`systemctl --user disable --now "$unit.timer"` と `systemctl --user stop "$unit.service"` で止め、`rm ~/.config/systemd/user/"$unit".{service,timer}` で消して `systemctl --user daemon-reload` を実行する。手で消したときは状態ファイル `~/.local/share/systemd/timers/stamp-$unit.timer` も消す。残すと、同じジョブ名で作り直したときに逃した回として 1 回すぐに実行される。

## ISSUE トリガー

GitHub ISSUE のラベルを検知し、認可された ISSUE に route のコマンドを 1 回だけ起動する。監視は読み取りだけで、GitHub にはコメントもラベルも書き込まない。設計と設定項目は [AGENTS.md](AGENTS.md#issue-トリガーautomation-issue) を参照する。

`gh` は 2.48 以上が要る（`gh api --slurp` を使う）。古いと `unknown flag: --slurp` で止まる。Ubuntu 24.04 の標準の `gh` は 2.45 なので、新しい `gh` を入れる。別のフォルダに入れたら、スケジューラーからも使えるよう `timer.yaml` の `extra_path` に書く。

設定は `automation init --issue` で作る（見本は [github-issue.example.yaml](config/github-issue.example.yaml)。置き場所は `timer.yaml` と同じ `~/.config/automation/`）。clone の中で使うなら、見本を `config/github-issue.yaml` にコピーしてもよい。1 つの設定は 1 つのリポジトリを監視する。`routes` のラベルごとに起動するコマンドを書き、見本では `tool:claude-code` を [`issue-to-pr`](../issue-to-pr/README.md) へつなぐ。`issue-to-pr` と `--checkout`（対象リポジトリの手元の clone）は、絶対パスに置き換える。`tool:echo` は引数を表示するだけの動作確認用。

```powershell
$issue = 'workflow/automation/config/github-issue.yaml'
uv run --locked automation issue poll --dry-run --config $issue
uv run --locked automation issue poll --config $issue
uv run --locked automation issue attempts list --config $issue
uv run --locked automation issue attempts show --config $issue 12
uv run --locked automation issue attempts reset --config $issue 12
```

`poll` は 1 周期だけ処理して終了する。route のコマンドを起動するので、先に `poll --dry-run`（下見）で中身を確かめられる。下見は、次の `poll` で起動する ISSUE と、飛ばす ISSUE（未認可・試行済み・1 周期の上限）を理由つきで表示する。コマンドは起動せず、試行も記録せず、フォルダや DB も作らない。

```text
[dry-run] 起動する: #12 (label=tool:claude-code)
[dry-run] 飛ばす: #13 (label=tool:claude-code) 未認可（ラベルを付けた人: outsider）
[dry-run] 飛ばす: #9 (label=tool:claude-code) 試行済み
[dry-run] 飛ばす: #14 (label=tool:claude-code) 1 周期の上限（1 件）に達したため次回以降
[dry-run] 起動する 1 件 / 飛ばす 3 件（ラベルごと）
```

- 下見の結果は、その時点のもの。`poll` までにラベルや ISSUE が変わったり、別の `poll` が動いたりすれば変わる。
- 「起動する」は ISSUE を選ぶ判定だけを表す。route の実行ファイルや `--checkout` のパスは確かめない。見本の `/path/to/issue-to-pr` が残っていても「起動する」と出て、`poll` では起動に失敗し、試行済みになる。
- 認可はラベルごとなので、1 つの ISSUE が、あるラベルでは「未認可」、別のラベルでは「起動する」と出ることがある。
- `poll` も下見も、1 つのラベルにつき新しい 30 件までしか見ない。それより古い ISSUE は、飛ばす側にも出ない。
- 下見は、上限に達した後の ISSUE も `gh` で判定する。ラベルの付いた ISSUE が多いと時間がかかる。そこで `gh` が失敗すると、`poll` は成功するのに下見だけが終了コード 1 で終わることがある。途中で失敗した下見は、それまでの行を残し、最後の集計の行を出さない。

`attempts list` は試行の記録を新しい順に、この端末のローカル時刻で表示する（番号・開始時刻・結果。読むだけで、フォルダや DB を作らない）。ログのパスは `attempts show` で見る。`attempts reset` は試行済みの ISSUE を次の周期で再試行できるようにする。単体 clone では `uv run --project automation automation issue …` を使い、`$issue` の先頭の `workflow/` を外す。

周期の起動は timer のジョブに任せる。見本の `github-issue-poll` は `automation issue poll` を 15 分ごとに起動する。登録は [Windows](#windows-で登録する)・[macOS](#macos-で登録する)・[Linux](#linux-で登録する) の手順と同じ。

タイムアウトは次の順に長くする。route の `timeout_seconds` は起動先の全体のタイムアウトより長くする。timer ジョブの `timeout_seconds` は最も長い route の `timeout_seconds` × `max_issues_per_cycle` より長くし、gh の呼び出しの分も足す。

既存の監視から切り替える手順は [移行](#移行) を参照する。

## PowerShell スクリプトを実行する

PowerShell スクリプトも `command` の配列で起動する。たとえばスクリプト `C:\Ops\daily.ps1` に引数 `-Target "daily report"` を渡す。ここでの `cwd` はスクリプトが前提とする作業ディレクトリ。ISSUE 監視を止めて切り替える場合は [移行](#移行) も参照する。

### Windows の設定例

```yaml
jobs:
  - name: daily-report
    enabled: true
    command:
      - 'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe'
      - "-NoProfile"
      - "-ExecutionPolicy"
      - "Bypass"
      - "-File"
      - 'C:\Ops\daily.ps1'
      - "-Target"
      - "daily report"
    cwd: 'C:\Ops'
    schedule:
      type: daily
      time: "09:00"
```

タスクの実行ユーザーで、設定を読み込み、同期予定を確認し、手動実行する。

```powershell
uv run --locked python -c "from pathlib import Path; import sys; from automation.triggers.timer.config import load_config; load_config(Path(sys.argv[1]))" $jobs
uv run --locked automation timer sync $jobs --dry-run
uv run --locked automation timer run $jobs daily-report
if ($LASTEXITCODE -ne 0) { throw "daily-report failed ($LASTEXITCODE)" }
```

`sync --dry-run` でほかのタスクに意図しない削除がないことを確認する。手動実行が成功したら `uv run --locked automation timer sync $jobs` で登録し、`uv run --locked automation timer list $jobs` とタスクの最終実行結果を確認する。タスクは同期時の Python と設定 YAML を絶対パスで参照する。

コマンド・引数・`cwd`・タイムアウトの編集は次回起動から反映される。時刻・曜日・周期や登録状態を変えるときは再同期する。

### macOS の設定例

`command -v pwsh` でインストール済みの PowerShell の絶対パスを調べる。Windows 固有のパス・モジュール・外部コマンドが macOS で使えるか確認し、スクリプトと `cwd` を macOS のパスに合わせる。

```yaml
jobs:
  - name: daily-report
    enabled: true
    command:
      - /opt/homebrew/bin/pwsh
      - "-NoProfile"
      - "-File"
      - "/Users/example/作業 フォルダ/daily.ps1"
      - "-Target"
      - "daily report"
    cwd: "/Users/example/作業 フォルダ"
    schedule:
      type: daily
      time: "09:00"
```

GUI ログイン中の対象ユーザーで、`uv run --locked automation timer run "$jobs" daily-report` を実行し、出力と終了コードを確認してから、`sync --dry-run`、`sync`、`list` の順に実行する。Windows から移す場合は、先に Windows 側でジョブを無効にして同期し、起動済みプロセスの終了を確認する。

## 移行

旧 `workflow/schedule/ai-schedule`（`config/jobs.yaml`）と `workflow/schedule/issue-agent`（`config.toml`・`.env`・`data/state.db`・`data/logs/`）の設定を、この構成の設定へ移す手順。旧版の設定・状態の控えがある環境（旧タスクや旧 LaunchAgent が残っていた環境）で行う。旧版の控えがない環境では、対応表の「新」だけを書けばよい。

移行中は、旧版と新版の ISSUE 監視を同時に動かさない。両方が同じ `state.db` に対して ISSUE を処理しないよう、旧登録を先に無効化して削除してから新しい登録を有効にする。

### 設定の対応

| 旧                                                                                                                                       | 新                                                              | 変換                                                                                                                                                                                                                                                                                                             |
| ---------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `jobs.yaml` の `script`・`args`（Windows 専用）                                                                                          | `config/timer.yaml` の `command`                                | `command` の配列にする。例: `script: C:\Ops\daily.ps1`・`args: ["-Target", "daily report"]` は `['C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', 'C:\Ops\daily.ps1', '-Target', 'daily report']`。`name`・`enabled`・`schedule` はそのまま使う |
| `jobs.yaml` の `issue-agent-check`（`scripts/check.ps1` を `interval` で起動）                                                           | `config/timer.yaml` の `github-issue-poll`                      | `command` を `automation issue poll --config <github-issue.yaml の絶対パス>` の起動に置き換える（見本どおり）。`schedule` は既存の値を使う。`timeout_seconds` は route の最長の `timeout_seconds` × `max_issues_per_cycle` より長くする                                                                          |
| `issue-agent/config.toml` の `[github]` `owner`・`repo`                                                                                  | `config/github-issue.yaml` の `repository`（`owner/repo`）      | 1 設定は 1 リポジトリ。対象は引数の `--repository` として issue-to-pr に渡る                                                                                                                                                                                                                                     |
| `[github]` `tracked_tool_labels`・`supported_tool_labels`                                                                                | `routes`（`label` ごとの `command`・`timeout_seconds`）         | 既定 worker への暗黙の振り分けと、未対応ラベルへの返信はなくなる。`tool:claude-code` の route に `python -m issue_to_pr --repository {trigger: repository} --issue-number {trigger: issue_number}` を書く。`timeout_seconds` は必須                                                                              |
| `[execution]` の `command`（任意のコマンド）                                                                                             | 対応する route の `command`                                     | 省略時の既定 worker は持たない。使うコマンドは route に明示する                                                                                                                                                                                                                                                  |
| `[github]` `allowed_logins`                                                                                                              | `allowed_logins`                                                | 同じ意味。空なら collaborator と照合する                                                                                                                                                                                                                                                                         |
| `[limits]` `max_issues_per_cycle`                                                                                                        | `max_issues_per_cycle`（トップレベル）                          | 同じ意味。起動前の認可で飛ばした ISSUE は数えない                                                                                                                                                                                                                                                                |
| `[paths]` `state_db_path`・`log_dir`                                                                                                     | `state_db_path`・`log_dir`                                      | 相対パスは設定 YAML のあるディレクトリ基準。見本の `data/state.db`・`data/logs` は、設定を `workflow/automation/config/` に置けば `workflow/automation/config/data/` を指す                                                                                                                                      |
| `issue-agent/config.toml` の `[models]`・`[limits]`（`max_turns`・`agent_timeout_seconds`・`max_budget_usd`）・`[paths]` `worktree_root` | `issue-to-pr/config.toml`（同名の節）                           | 同じ値を使える。既定の `worktree_root`（`../../../ai-worktrees`）は、clone の中の `config.toml` に書けばアンブレラの親の `ai-worktrees` に解決する。相対パスは設定ファイルのフォルダが基準                                                                                                                       |
| `[limits]` `worker_timeout_seconds`                                                                                                      | `issue-to-pr/config.toml` の `[limits]` `total_timeout_seconds` | 名前だけ変わる。route の `timeout_seconds` はこれより長くする                                                                                                                                                                                                                                                    |
| `issue-agent/.env`（`ANTHROPIC_API_KEY`）                                                                                                | `workflow/issue-to-pr/.env`                                     | 内容をそのまま移す。どちらも gitignore 済みで、Git には載らない                                                                                                                                                                                                                                                  |

環境変数の対応:

| 旧                                                                                                                                                                                                                            | 新                                                                                                                                        |
| ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- |
| `ISSUE_AGENT_MAX_TURNS`・`ISSUE_AGENT_AGENT_TIMEOUT_SECONDS`・`ISSUE_AGENT_MAX_BUDGET_USD`・`ISSUE_AGENT_WORKTREE_ROOT`                                                                                                       | `ISSUE_TO_PR_MAX_TURNS`・`ISSUE_TO_PR_AGENT_TIMEOUT_SECONDS`・`ISSUE_TO_PR_MAX_BUDGET_USD`・`ISSUE_TO_PR_WORKTREE_ROOT`（名前だけ変わる） |
| `ISSUE_AGENT_WORKER_TIMEOUT_SECONDS`                                                                                                                                                                                          | `ISSUE_TO_PR_TOTAL_TIMEOUT_SECONDS`                                                                                                       |
| `ISSUE_AGENT_OWNER`・`ISSUE_AGENT_REPO`・`ISSUE_AGENT_TOOL_LABELS`・`ISSUE_AGENT_SUPPORTED_TOOL_LABELS`・`ISSUE_AGENT_ALLOWED_LOGINS`・`ISSUE_AGENT_MAX_ISSUES_PER_CYCLE`・`ISSUE_AGENT_STATE_DB_PATH`・`ISSUE_AGENT_LOG_DIR` | 廃止。automation の設定 YAML に書く。automation には環境変数による上書きがない                                                            |

### 状態とログ

- `state.db`: 旧 `workflow/schedule/issue-agent/data/state.db` を `workflow/automation/config/data/state.db`（設定の `state_db_path`）にコピーする。移動はしない。スキーマは変えていないので、`automation issue attempts show` で既存の試行記録がそのまま見える。ISSUE 番号がキーなので、対象リポジトリごとに DB を分ける。
- `logs/`: 旧 `workflow/schedule/issue-agent/data/logs/` を `workflow/automation/config/data/logs/`（設定の `log_dir`）にコピーする。`state.db` の `log_file` 列には旧ログの絶対パスが入っているため、旧ログは消さずに残す。新しいログは新しい `log_dir` に保存される。
- 旧版へ戻す場合に備え、旧の `data/` は移行が終わるまで消さない。

### 旧登録の確認と削除

新しい同期は `com.fdshg693.automation.timer.*`（macOS）と `\Automation\`（Windows）、`automation-timer-*`（Linux）だけを扱う。旧版は Linux に対応していなかったので、Linux に旧登録はない。旧版の登録は自動では消えないので、次で残っていないことを確認する。残っていれば削除する。

macOS（GUI ログイン中の対象ユーザーで実行）:

```sh
launchctl print "gui/$(id -u)" | rg 'com\.fdshg693\.ai-schedule\.'   # 出力がないこと
ls "$HOME/Library/LaunchAgents" | rg 'com\.fdshg693\.ai-schedule\.'  # 出力がないこと
```

残っていた場合は、旧 README の復旧手順と同じく、ラベルを確かめてから解除し、plist を消す。旧ログ（`~/Library/Logs/ai-schedule/`）は消さない。

```sh
label='com.fdshg693.ai-schedule.<残っていたラベル>'
launchctl bootout "gui/$(id -u)/$label"
rm "$HOME/Library/LaunchAgents/$label.plist"
```

Windows（タスクの実行ユーザーで実行）:

```powershell
schtasks /Query /FO LIST | findstr /I "AI-Schedule"   # 出力がないこと（\AI-Schedule\ 配下が空）
schtasks /Delete /TN '\AI-Schedule\<残っていたタスク名>' /F   # 残っていた場合だけ
```

### 再登録

1. 見本から設定を作る。`cp config/timer.example.yaml config/timer.yaml` と `cp config/github-issue.example.yaml config/github-issue.yaml` を実行し、上の対応表で編集する。`github-issue-poll` を含め、その環境で管理する全ジョブを `timer.yaml` に入れる。
2. 旧登録が残っていないことを確認する（上の手順）。
3. 同期する。Windows は [Windows で登録する](#windows-で登録する)、macOS は [macOS で登録する](#macos-で登録する)、Linux は [Linux で登録する](#linux-で登録する) の順に実行する。`sync --dry-run` で作成・更新・削除の対象を確認し、`sync`、`list` の順に進める。
4. `github-issue-poll` の初回の発火で、既存の試行記録がある ISSUE がスキップされることを確認する（[macOS での確認手順](#macos-での確認手順)の 1）。

### 戻し方

旧版へ戻すのは、新版の運用で問題が出て、旧版に明示的に切り替える判断をしたときに限る。

1. 新構成の全ジョブを `enabled: false` にして `automation timer sync` で登録解除する。起動済みの処理（`issue-to-pr` や子プロセス）が終わったことを確認する。
2. `workflow/` を旧リビジョンに切り替える。旧リビジョンは `f9390fd^`（`schedule/ai-schedule` と `schedule/issue-agent` が旧の形で残っている最後のコミット）。
3. 1 の時点で控えた旧の設定（`jobs.yaml`・`config.toml`・`.env`）を戻す。状態は控えではなく**最新の**記録（設定の `state_db_path`）を旧の `schedule/issue-agent/data/state.db` にコピーする。切替後に増えた試行記録を旧版でも使い、同じ ISSUE の二重処理を防ぐため。ログも同様に新しいものを戻す。
4. 旧版で `uv run --locked ai-schedule sync <旧 jobs.yaml>` を実行し、`ai-schedule list` で旧ジョブが登録されたことを確認する。旧ジョブが起動することも確認する。

## macOS での確認手順

移行の後に、専用ユーザーか隔離環境で次を確認する。テスト用の ISSUE とテスト用リポジトリを使い、本番のリポジトリには触れない。実施したら、日付と各項目の結果をこの節の「状態」に書く。

状態: 未実施（2026-11-30 の構成変更の時点では、macOS の実機で確認していない）。

1. `automation issue poll` を設定の `repository` に対して手動で 1 周期実行し、既存の試行記録がある ISSUE がスキップされることを確認する（`automation issue attempts show` で試行済みを確かめる）。
2. 引数を表示する route（見本の `tool:echo`）を付けたテスト ISSUE で、ログにリポジトリ・ISSUE 番号・ラベルが出ることを確認する。
3. route を `tool:claude-code`（`issue-to-pr`）に切り替え、テスト用リポジトリで PR の作成と ISSUE への返信まで通ることを確認する（[issue-to-pr の確認手順](../issue-to-pr/README.md#github-テスト用リポジトリで確認する)）。
4. `automation timer sync --dry-run`・`sync`・`list` で登録し、LaunchAgent（`com.fdshg693.automation.timer.<hash>`）から `github-issue-poll` が発火することを確認する。発火時刻と `last exit code` を記録する。

旧構成（ai-schedule）で未確認だった次の項目も、隔離環境で確認する。

5. GUI ログアウト時に、稼働中のジョブの子孫プロセスが終わること。再ログイン後に登録が残り、次の発火で動くこと。
6. スリープ中に予定された日次・週次の回が、復帰後にまとめて起動すること。
7. タイムゾーンを切り替えた後も、ローカル時刻で発火すること。夏時間で欠落・重複する時刻を実測できたかを記録する（実測できなければ、できなかったことを記録する）。

`extra_path` は後から足した設定で、これも macOS の実機では未確認。

8. `extra_path` にだけあるコマンド（Homebrew の `gh` など）を使うジョブを登録し、LaunchAgent から起動した回で、そのコマンドが見つかって成功すること（[スケジューラーからの PATH を補う](#スケジューラーからの-path-を補う)）。

## Windows 実機の確認項目

状態: 8 だけを 2026-12-28 に Windows 11 Pro 26H2（ビルド 26300.10251）で確認した。1〜7 は未確認（2026-11-30 の構成変更の後、Windows 実機で確認していない）。

1〜7 は、専用のテスト環境で、空白と日本語を含むパスに Python 環境・設定 YAML・作業ディレクトリを置いて確認する。`sync` は `\Automation\` 配下全体を対象にするため、稼働中の環境では全ジョブを含む YAML を使う。実施したら、日付・Windows のバージョン・各項目の結果をこの節の「状態」に書く。

1. 旧 `script` ジョブの登録と起動を、切替の前の基準として確認する。そのうえで同じ名前の `command` に置き換えて再同期し、旧 `\AI-Schedule\` のタスクが残っていないことを確認する（[旧登録の確認と削除](#旧登録の確認と削除)）。
2. テストジョブの子コマンドで受け取った引数（空白・日本語・二重引用符を含む値）をファイルに記録し、`{trigger: job_name}` と `{trigger: started_at}` が一つの値ずつ届くことを確認する。
3. 子コマンドを終了コード 23 で終了させ、`automation timer run` の終了コードと `schtasks /Query /TN '\Automation\<name>' /V /FO LIST` の最終結果が 23 になることを確認する。登録タスクを手動で起動する場合は `schtasks /Run /TN '\Automation\<name>'` を使う。
4. `timeout_seconds` より長く待ってファイルを作る子プロセス（孫を含む）を起動し、最終結果が 124 になること、子プロセスが終了してファイルが作られないことを確認する。
5. `command` の引数を同期せずに編集して起動し、ログの値が変わることを確認する。周期を変えた場合は、同期後のトリガーを確認する。
6. `enabled: false` にしたテストジョブと YAML から外したテストジョブを同期し、`\Automation\<name>` だけが削除され、`\Automation\` の外にある別のテストタスクが残ることを確認する。
7. `github-issue-poll` を登録し、`\Automation\github-issue-poll` が設定どおりに `automation issue poll` を起動すること、試行記録が増えることをテスト用の設定で確認する。
8. `interval` 1 分のジョブを `sync` で登録し、タスクの引数に `--scheduled` が入ること、タスクスケジューラが起動した回が `automation timer history` と `timer list` の「最後の成功」に「スケジューラー」と出ること、`timer run` で手動で起動した回が「手動」と出ることを確認する。— 確認済み（確認後に登録を解除し、`\Automation\` にタスクが残っていないことを確かめた）

## Linux（WSL）での確認項目

状態: 2026-12-15 に Ubuntu 24.04 on WSL2（systemd 255、linger なし）で確認した。確認用のジョブだけを含む YAML を使い、確認後に `systemctl --user list-unit-files 'automation-timer-*'` が 0 件であることを確かめた。 8〜10 は 2026-12-29 に Ubuntu 24.04.4（systemd 255、linger あり）で確認した。登録済みのジョブがある YAML に確認用のジョブを足し、確認後に消して同期し、元のジョブの登録だけが残ることを確かめた。

1. `sync --dry-run`・`sync`・`list` で `interval` 1 分のジョブを 3 件登録し、`list-timers` で有効化から 1 分後に初回発火した。`journalctl --user -u <unit>.service` に起動と終了が記録された。— 確認済み
2. 子コマンドが受け取った引数で、`{trigger: job_name}`（日本語・空白を含む）・`{trigger: started_at}`・二重引用符を含む固定引数がそれぞれ 1 つの値で届いた。— 確認済み
3. 終了コード 23 のジョブで `systemctl --user show -p ExecMainStatus` が 23 になった。— 確認済み
4. `timeout_seconds` を超えたジョブで `ExecMainStatus` が 124 になり、子プロセスが待機後に作るファイルは作られなかった。— 確認済み
5. `command` の引数を同期せずに編集し、次の回から新しい引数で起動した。— 確認済み
6. `enabled: false` にしたジョブと YAML から外したジョブを同期し、そのジョブの `.service`・`.timer` だけが消えた。`daily` のジョブでは状態ファイル `stamp-<unit>.timer` も消えた。— 確認済み
7. `wsl --shutdown` で WSL を止めている間に逃した `daily` の回が、起動後に `Persistent=true` で 1 回だけ実行されること。— 未確認（`systemctl --user restart` での追い実行は実装前の調査で確認済み）
8. `interval` 1 分のジョブで、`.service` に `AUTOMATION_TIMER_SCHEDULED=1` が入り、systemd が起動した回が `automation timer history` と `timer list` の「最後の成功」に「スケジューラー」と出た。`timer run` で手動で起動した回は「手動」と出た。— 確認済み
9. `/usr/bin` に無い `uv`（mise の shims のフォルダにだけある）を、`command` の先頭に書いたジョブと、子プロセスから呼ぶジョブが、`extra_path` にそのフォルダを書くと systemd からの回で成功した。`extra_path` を消すと、再同期せずに次の回から、前者は「起動エラー」、後者は「失敗」になった。— 確認済み
10. `automation issue poll` のジョブを systemd から起動し、`issue-to-pr` がテスト用リポジトリに PR を作って ISSUE に返信した。Ubuntu 標準の `gh` 2.45 では ISSUE の認可を調べる所で失敗したので、新しい `gh`（2.108）のフォルダを `extra_path` に書いて通した。— 確認済み

設定項目の詳細は [AGENTS.md](AGENTS.md) を参照。
