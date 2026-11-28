# automation

トリガーを契機に、設定したコマンドを共通ランナーで実行する。現在のトリガーは時刻（`automation timer`）と GitHub ISSUE（`automation issue`）。設計と設定項目は [AGENTS.md](AGENTS.md) を参照する。

`automation timer sync` は YAML の有効ジョブを Windows タスクスケジューラの `\Automation\<name>` または macOS のログインユーザーの LaunchAgent に登録する。無効化したジョブや YAML から外したジョブは次の同期で登録解除される。同期にはその環境で管理する全ジョブを含む YAML を使う。スケジューラーは `automation timer run` を通して設定を読み直し、対象ジョブを一度実行する。

## 設定と手動実行

アンブレラのルートで `uv sync --locked` を実行し、初回は [timer.example.yaml](config/timer.example.yaml) を `config/timer.yaml` にコピーする。設定例のジョブを使う場合は、実行ファイルなどのパスを編集して対象だけを有効にする。

```powershell
$jobs = 'workflow/automation/config/timer.yaml'
uv run --locked automation timer run $jobs example-daily-job
uv run --locked automation timer run $jobs example-trigger-arguments
```

`example-daily-job` は固定の引数列を実行する。`example-trigger-arguments` は `{trigger: job_name}` と `{trigger: started_at}` を別々の引数に渡す。時刻は起動時点の UTC を ISO 8601 形式で渡す。`cwd` の既定値は YAML のあるディレクトリ。相対 `cwd` もそこを基準に解決する。

単体 clone では、ルートから `uv run --project automation automation …` を使い、`$jobs` の先頭の `workflow/` を外す。

## Windows で登録する

対象ジョブの実行とタスクの登録に必要な権限を持つユーザーで実行する。アンブレラのルートで上の `$jobs` を設定し、次の順に実行する。

```powershell
uv run --locked automation timer sync $jobs --dry-run
uv run --locked automation timer sync $jobs
uv run --locked automation timer list $jobs
```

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
- スケジューラーは同期時の Python と YAML を絶対パスで参照する。環境を作り直したり、YAML を移動したりしたら、移動先から再同期する。`launchd` の標準 PATH は `/usr/bin:/bin:/usr/sbin:/sbin`。Homebrew などのツールには実行ファイルの絶対パスを指定する。
- `daily` と `weekly` は macOS のローカル時刻で発火し、スリープ中に予定された回は復帰時にまとめて起動する。タイムゾーンの切り替わりや、夏時間の移行で欠落・重複する時刻の実行は保証しない。
- `interval` は 1〜71,582,788 分。初回ロード・再ロード時は指定周期が経過してから初回発火する。スリープ中や実行中の回は繰り越さない。変更のないロード済みジョブは再同期しても再ロードされない。
- 標準出力と標準エラーは `~/Library/Logs/automation/<label>.stdout.log` と `<label>.stderr.log` に保存される。登録解除後もログは残る。

### macOS の復旧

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

## ISSUE トリガー

GitHub ISSUE のラベルを検知し、認可された ISSUE に route のコマンドを 1 回だけ起動する。監視は読み取りだけで、GitHub にはコメントもラベルも書き込まない。設計と設定項目は [AGENTS.md](AGENTS.md#issue-トリガーautomation-issue) を参照する。

設定は [github-issue.example.yaml](config/github-issue.example.yaml) を `config/github-issue.yaml` にコピーして作る。1 つの設定は 1 つのリポジトリを監視する。`routes` のラベルごとに起動するコマンドを書き、見本では `tool:claude-code` を `python -m issue_to_pr` へつなぐ。`python` は issue-to-pr の環境の Python の絶対パスに置き換える。`tool:echo` は引数を表示するだけの動作確認用。

```powershell
$issue = 'workflow/automation/config/github-issue.yaml'
uv run --locked automation issue poll --config $issue
uv run --locked automation issue attempts show --config $issue 12
uv run --locked automation issue attempts reset --config $issue 12
```

`poll` は 1 周期だけ処理して終了する。`attempts reset` は試行済みの ISSUE を次の周期で再試行できるようにする。単体 clone では `uv run --project automation automation issue …` を使い、`$issue` の先頭の `workflow/` を外す。

周期の起動は timer のジョブに任せる。見本の `github-issue-poll` は `automation issue poll` を 15 分ごとに起動する。登録は [Windows](#windows-で登録する) と [macOS](#macos-で登録する) の手順と同じ。

タイムアウトは次の順に長くする。route の `timeout_seconds` は起動先の全体のタイムアウトより長くする。timer ジョブの `timeout_seconds` は最も長い route の `timeout_seconds` × `max_issues_per_cycle` より長くし、gh の呼び出しの分も足す。

既存の issue-agent の監視から切り替える手順は [issue-agent の README](../schedule/issue-agent/README.md#既存の監視を切り替える) を参照する。

## PowerShell スクリプトを実行する

PowerShell スクリプトも `command` の配列で起動する。たとえばスクリプト `C:\Ops\daily.ps1` に引数 `-Target "daily report"` を渡す。ここでの `cwd` はスクリプトが前提とする作業ディレクトリ。ISSUE 監視を止めて切り替える場合は [試行履歴を引き継ぐ手順](../schedule/issue-agent/README.md#既存の監視を切り替える) も参照する。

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

## macOS 実機で確認する項目

専用ユーザーか隔離環境で、空白・日本語を含む設定ファイルと作業ディレクトリを使う。

1. `sync --dry-run` で plist と GUI サービスが変化しないことを確認する。同期して `list`、plist と `launchctl print "$target"` を照合し、同じ設定で再同期して再ロードがないことを確認する。
2. 現在時刻に近い日次・複数曜日の週次と短い周期を登録して、実際にタイマーで発火した時刻を記録する。引用符を含む引数が一つの値で届くこと、`cwd`、両方のログと `last exit code` を確認する。手動起動で切り分ける場合は `launchctl kickstart "$target"` を使う。
3. 長時間ジョブが次の周期と重ならないことを確認する。実行中の周期変更・無効化・YAML からの削除で子と同じプロセスグループの孫も終了することを確かめる。更新されたジョブは再ロードから新周期で発火し、旧プロセスと重複しないことを確認する。一時的に `bootout` して plist を残し、`list` の「未ロード」と再同期での修復を確認する。
4. 隔離環境で GUI ログアウト時の子孫終了と再ログイン後の再登録、スリープ中の予定時刻をまたいだ復帰後の発火、タイムゾーン切り替え後のローカル時刻での発火を確認する。夏時間の欠落・重複時刻を実測できたかも記録する。

## Windows 実機で確認する項目

専用のテスト環境で、空白と日本語を含むパスに Python 環境・設定 YAML・作業ディレクトリを置く。`sync` は `\Automation\` 配下全体を対象にするため、稼働中の環境では全ジョブを含む YAML を使う。

1. テストジョブの子コマンドで受け取った引数をファイルに記録し、空白・日本語・二重引用符を含む引数が一つの値のまま届くことを確認する。子コマンドを終了コード 23 で終了させ、`run` の終了コードと `schtasks /Query /TN '\Automation\daily-report' /V /FO LIST` の最終結果が 23 になることを確認する。登録タスクを手動で起動する場合は `schtasks /Run /TN '\Automation\daily-report'` を使う。
2. `timeout_seconds` より長く待ってファイルを作る子プロセスを起動し、最終結果が 124 になり、子プロセスが終了してファイルも作成されないことを確認する。
3. `command` の引数を編集して同期せずに再度起動し、ログの値が変わることを確認する。周期を変更した場合は同期後のトリガーを確認する。
4. `enabled: false` にしたジョブと YAML から外したジョブを同期し、同じタスクパスから削除され、`\Automation\` 配下以外のタスクが残ることを確認する。

設定項目の詳細は [AGENTS.md](AGENTS.md) を参照。
