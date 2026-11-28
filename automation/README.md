# ai-schedule

`ai-schedule sync` は YAML の有効ジョブを Windows タスクスケジューラの `\AI-Schedule\<name>` または macOS のログインユーザーの LaunchAgent に登録する。無効化したジョブや YAML から外したジョブは次の同期で登録解除される。同期にはその環境で管理する全ジョブを含む YAML を使う。

`command` 形式は両 OS で使える。スケジューラーは `ai-schedule run` を通して設定を読み直し、対象ジョブを一度実行する。従来の `script` / `args` 形式は Windows 専用で、スケジューラーから PowerShell を直接起動する。macOS では有効な旧形式を `command` に移行してから同期する。無効な旧形式は共用 YAML に残せる。

## 設定と手動実行

アンブレラのルートで `uv sync --locked` を実行し、初回は [jobs.example.yaml](config/jobs.example.yaml) を `config/jobs.yaml` にコピーする。設定例のジョブを使う場合は、実行ファイルなどのパスを編集して対象だけを有効にする。

```powershell
$jobs = 'workflow/schedule/ai-schedule/config/jobs.yaml'
uv run --locked ai-schedule run $jobs example-fixed-command
uv run --locked ai-schedule run $jobs example-trigger-arguments
```

`example-fixed-command` は固定の引数列を実行する。`example-trigger-arguments` は `{trigger: job_name}` と `{trigger: started_at}` を別々の引数に渡す。時刻は起動時点の UTC を ISO 8601 形式で渡す。新形式の `cwd` の既定値は YAML のあるディレクトリ。相対 `cwd` もそこを基準に解決する。

単体 clone では、ルートから `uv run --project schedule/ai-schedule ai-schedule …` を使い、`$jobs` の先頭の `workflow/` を外す。

## Windows で登録する

対象ジョブの実行とタスクの登録に必要な権限を持つユーザーで実行する。アンブレラのルートで上の `$jobs` を設定し、次の順に実行する。

```powershell
uv run --locked ai-schedule sync $jobs --dry-run
uv run --locked ai-schedule sync $jobs
uv run --locked ai-schedule list $jobs
```

## macOS で登録する

対象ユーザーの GUI ログイン中に、そのユーザーで実行する。アンブレラのルートで次を実行する。

```sh
uv sync --locked
jobs=workflow/schedule/ai-schedule/config/jobs.yaml
cp -n "${jobs%.yaml}.example.yaml" "$jobs"
# jobs.yaml の実行パスとスケジュールを編集し、使うジョブを有効にする
uv run --locked ai-schedule sync "$jobs" --dry-run
uv run --locked ai-schedule sync "$jobs"
uv run --locked ai-schedule list "$jobs"
```

単体 clone のルートでは、`jobs=schedule/ai-schedule/config/jobs.yaml` とし、`uv run --project schedule/ai-schedule ai-schedule …` で実行する。`sync --dry-run` で作成・更新・修復・削除の対象を確認してから同期する。`list` は登録済みの plist とロード状態、YAML から外れて次回削除される登録を表示する。別の YAML を使って同期すると、そこに含まれない既存ジョブが削除対象になる。

- plist は `~/Library/LaunchAgents/com.fdshg693.ai-schedule.<hash>.plist` に置かれ、GUI ログインでロードされる。ログアウトや電源オフ中の実行は繰り越さない。
- 新形式は同期時の Python と YAML を絶対パスで参照する。環境を作り直したり、YAML を移動したりしたら、移動先から再同期する。`launchd` の標準 PATH は `/usr/bin:/bin:/usr/sbin:/sbin`。Homebrew などのツールには実行ファイルの絶対パスを指定する。
- `daily` と `weekly` は macOS のローカル時刻で発火し、スリープ中に予定された回は復帰時にまとめて起動する。タイムゾーンの切り替わりや、夏時間の移行で欠落・重複する時刻の実行は保証しない。
- `interval` は 1〜71,582,788 分。初回ロード・再ロード時は指定周期が経過してから初回発火する。スリープ中や実行中の回は繰り越さない。変更のないロード済みジョブは再同期しても再ロードされない。
- 標準出力と標準エラーは `~/Library/Logs/ai-schedule/<label>.stdout.log` と `<label>.stderr.log` に保存される。登録解除後もログは残る。

### macOS の復旧

対象ジョブ名からラベルを求める。ここではジョブ名を `daily-report` としている。単体 clone では `uv run --locked` を `uv run --project schedule/ai-schedule` に置き換える。

```sh
domain="gui/$(id -u)"
label=$(uv run --locked python -c 'from ai_schedule.macos_launch_agent import agent_label; import sys; print(agent_label(sys.argv[1]))' daily-report)
target="$domain/$label"
plist="$HOME/Library/LaunchAgents/$label.plist"
launchctl print "$target"
tail -n 50 "$HOME/Library/Logs/ai-schedule/$label.stderr.log"
tail -n 50 "$HOME/Library/Logs/ai-schedule/$label.stdout.log"
```

- `list` が「未ロード」を示す場合は、Python・YAML・実行ファイル・`cwd` の場所と対象ユーザーの権限を確認する。修正後に全ジョブを含む YAML で再同期する。`bootstrap` に失敗して残った plist も再同期でロードを試みる。
- `bootstrap` が I/O エラーを返したら、`launchctl print "$domain"` で GUI ドメイン、`launchctl print "$target"` の `path` で同名サービスの登録元、`ls -l "$plist"` で plist の所有者と権限、`launchctl print-disabled "$domain"` で無効化状態の順に確認する。外部から無効化されていた場合は、ユーザー・ラベル・登録元が対象の管理ジョブと一致することを確認し、`launchctl enable "$target"` を実行して再同期する。
- plist だけを手動で消してサービスが残った場合は、`launchctl print "$target"` で対象ユーザー・ラベル・登録元のパスを照合する。対象のサービスを確認できたら `launchctl bootout "$target"` で解除し、`launchctl print "$target"` で消えたことを確認してから再同期する。

## 既存の PowerShell ジョブを移行する

旧設定と稼働版を控える。旧設定の対象ジョブを `enabled: false` にして同期し、登録が消えたことと、起動済みのスクリプトが終了したことを確認する。ISSUE 監視を止める場合は [試行履歴を引き継ぐ手順](../issue-agent/README.md#既存の監視を切り替える) も参照する。

たとえば既存ジョブの `script: C:\Ops\daily.ps1` と `args: ["-Target", "daily report"]` を次の `command` に置き換える。`name` と `schedule` には既存の値を使う。ここでの `cwd` はスクリプトが前提とする作業ディレクトリ。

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

タスクの実行ユーザーで、新設定を読み込み、同期予定を確認し、手動実行する。

```powershell
uv run --locked python -c "from pathlib import Path; import sys; from ai_schedule.config import load_config; load_config(Path(sys.argv[1]))" $jobs
uv run --locked ai-schedule sync $jobs --dry-run
uv run --locked ai-schedule run $jobs daily-report
if ($LASTEXITCODE -ne 0) { throw "daily-report failed ($LASTEXITCODE)" }
```

無効にして同期した直後は、同じタスクパスへの作成が表示される。ほかのタスクに意図しない削除がないことを確認する。手動実行が成功したら `uv run --locked ai-schedule sync $jobs` で登録し、`uv run --locked ai-schedule list $jobs` とタスクの最終実行結果を確認する。新形式のタスクは同期時の Python と設定 YAML を絶対パスで参照する。

コマンド・引数・`cwd`・タイムアウトの編集は次回起動から反映される。時刻・曜日・周期や登録状態を変えるときは再同期する。旧形式は PowerShell を直接登録するため、引数の変更も再同期で反映される。

### macOS の設定例

`command -v pwsh` でインストール済みの PowerShell の絶対パスを調べる。Windows 固有のパス・モジュール・外部コマンドが macOS で使えるか確認し、スクリプトと `cwd` を移行先に合わせる。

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

GUI ログイン中の対象ユーザーで、`uv run --locked ai-schedule run "$jobs" daily-report` を実行し、出力と終了コードを確認する。旧環境でジョブの登録解除と起動済みプロセスの終了を確認してから、macOS で `sync --dry-run`、`sync`、`list` の順に実行する。

### 移行の取り消し

移行先で対象ジョブを無効にして同期し、起動済みの処理が終了したことを確認する。旧環境で控えた稼働版と旧 YAML を復元し、`sync --dry-run`、`sync`、`list` を実行する。元のタスクパスに旧アクションとスケジュールが戻り、起動できることを確認する。

## macOS 実機で確認する項目

専用ユーザーか隔離環境で、空白・日本語を含む設定ファイルと作業ディレクトリを使う。

1. `sync --dry-run` で plist と GUI サービスが変化しないことを確認する。同期して `list`、plist と `launchctl print "$target"` を照合し、同じ設定で再同期して再ロードがないことを確認する。
2. 現在時刻に近い日次・複数曜日の週次と短い周期を登録して、実際にタイマーで発火した時刻を記録する。引用符を含む引数が一つの値で届くこと、`cwd`、両方のログと `last exit code` を確認する。手動起動で切り分ける場合は `launchctl kickstart "$target"` を使う。
3. 長時間ジョブが次の周期と重ならないことを確認する。実行中の周期変更・無効化・YAML からの削除で子と同じプロセスグループの孫も終了することを確かめる。更新されたジョブは再ロードから新周期で発火し、旧プロセスと重複しないことを確認する。一時的に `bootout` して plist を残し、`list` の「未ロード」と再同期での修復を確認する。
4. 隔離環境で GUI ログアウト時の子孫終了と再ログイン後の再登録、スリープ中の予定時刻をまたいだ復帰後の発火、タイムゾーン切り替え後のローカル時刻での発火を確認する。夏時間の欠落・重複時刻を実測できたかも記録する。

## Windows 実機で確認する項目

専用のテスト環境で、空白と日本語を含むパスに Python 環境・設定 YAML・作業ディレクトリを置く。`sync` は `\AI-Schedule\` 配下全体を対象にするため、稼働中の環境では全ジョブを含む YAML を使う。

1. 旧 `script` ジョブの登録・起動を確認し、上の手順で同じ名前の `command` に切り替える。
2. テストジョブの子コマンドで受け取った引数をファイルに記録し、空白・日本語・二重引用符を含む引数が一つの値のまま届くことを確認する。子コマンドを終了コード 23 で終了させ、`run` の終了コードと `schtasks /Query /TN '\AI-Schedule\daily-report' /V /FO LIST` の最終結果が 23 になることを確認する。登録タスクを手動で起動する場合は `schtasks /Run /TN '\AI-Schedule\daily-report'` を使う。
3. `timeout_seconds` より長く待ってファイルを作る子プロセスを起動し、最終結果が 124 になり、子プロセスが終了してファイルも作成されないことを確認する。
4. `command` の引数を編集して同期せずに再度起動し、ログの値が変わることを確認する。周期を変更した場合は同期後のトリガーを確認し、旧設定への復旧後に旧アクションを再度起動する。
5. `enabled: false` にしたジョブと YAML から外したジョブを同期し、同じタスクパスから削除され、`\AI-Schedule\` 配下以外のタスクが残ることを確認する。

設定項目の詳細は [AGENTS.md](AGENTS.md) を参照。
