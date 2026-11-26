# ai-schedule

`ai-schedule sync` は `config/jobs.yaml` の有効なジョブを Windows タスクスケジューラの `\AI-Schedule\<name>` に登録する。`ai-schedule run` は設定から有効なジョブを一度実行する。既存の `script` / `args` 形式も使える。

## 設定と手動実行

アンブレラのルートで `uv sync --locked` を実行し、初回は [jobs.example.yaml](config/jobs.example.yaml) を `config/jobs.yaml` にコピーする。設定例のジョブを使う場合は、実行ファイルなどのパスを編集して対象だけを有効にする。

```powershell
$jobs = 'workflow/schedule/ai-schedule/config/jobs.yaml'
uv run --locked ai-schedule run $jobs example-fixed-command
uv run --locked ai-schedule run $jobs example-trigger-arguments
```

`example-fixed-command` は固定の引数列を実行する。`example-trigger-arguments` は `{trigger: job_name}` と `{trigger: started_at}` を別々の引数に渡す。時刻は起動時点の UTC を ISO 8601 形式で渡す。新形式の `cwd` の既定値は YAML のあるディレクトリ。相対 `cwd` もそこを基準に解決する。

単体 clone では、ルートから `uv run --project schedule/ai-schedule ai-schedule …` を使い、`$jobs` の先頭の `workflow/` を外す。

## 既存の PowerShell ジョブを移行する

旧設定と稼働版を控える。旧設定の対象ジョブを `enabled: false` にして同期し、登録が消えたことと、起動済みのスクリプトが終了したことを確認する。ISSUE 監視を止める場合は [試行履歴を引き継ぐ手順](../issue-agent/README.md#既存の監視を切り替える) も参照する。

たとえば既存ジョブの `script: C:\Ops\daily.ps1` と `args: ["-Target", "daily report"]` を次の `command` に置き換える。`name` と `schedule` には既存の値を使う。ここでの `cwd` はスクリプトが前提とする作業ディレクトリ。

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

### 復旧

新設定で対象ジョブを無効にして同期し、起動済みの処理が終了したことを確認する。控えた稼働版と旧 YAML を復元し、旧版で `sync --dry-run`、`sync`、`list` を実行する。同じタスクパスに旧アクションとスケジュールが戻り、起動できることを確認する。

### Windows 実機で確認する項目

専用のテスト環境で、空白と日本語を含むパスに Python 環境・設定 YAML・作業ディレクトリを置く。`sync` は `\AI-Schedule\` 配下全体を対象にするため、稼働中の環境では全ジョブを含む YAML を使う。

1. 旧 `script` ジョブの登録・起動を確認し、上の手順で同じ名前の `command` に切り替える。
2. テストジョブの子コマンドで受け取った引数をファイルに記録し、空白・日本語・二重引用符を含む引数が一つの値のまま届くことを確認する。子コマンドを終了コード 23 で終了させ、`run` の終了コードと `schtasks /Query /TN '\AI-Schedule\daily-report' /V /FO LIST` の最終結果が 23 になることを確認する。登録タスクを手動で起動する場合は `schtasks /Run /TN '\AI-Schedule\daily-report'` を使う。
3. `timeout_seconds` より長く待ってファイルを作る子プロセスを起動し、最終結果が 124 になり、子プロセスが終了してファイルも作成されないことを確認する。
4. `command` の引数を編集して同期せずに再度起動し、ログの値が変わることを確認する。周期を変更した場合は同期後のトリガーを確認し、旧設定への復旧後に旧アクションを再度起動する。

設定項目の詳細は [AGENTS.md](AGENTS.md) を参照。
