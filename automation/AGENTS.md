# ai-schedule — YAML で定期ジョブを同期する CLI

`ai-schedule sync` は YAML の有効ジョブを登録し、`enabled: false` にしたジョブや YAML から削除したジョブを登録解除する。同期には、その環境で管理する全ジョブを含む YAML を使う。インストール・起動・復旧のコマンドは [README](README.md) を参照する。

- Windows は `schtasks.exe` で `\AI-Schedule\<name>` 配下を管理する。旧 `script` / `args` 形式は PowerShell を直接登録し、`command` 形式は `ai-schedule run` を登録する。
- macOS はログインユーザーの `gui/<uid>` に `command` 形式を登録する。永続 plist は `~/Library/LaunchAgents/com.fdshg693.ai-schedule.<hash>.plist`、出力は `~/Library/Logs/ai-schedule/` に保存する。ジョブ名に基づくラベル、plist の管理形式、ロード済みサービスの登録元を検証して操作対象を決める。旧形式の有効ジョブは同期前に `command` へ移行する。
- 両 OS とも、`command` 形式は同期時の Python と YAML を絶対パスで参照する。移動後は再同期する。アンブレラでは `issue-agent` のパス依存として本パッケージが入る。

## 設定ファイル(`config/jobs.yaml`)のフォーマット

次は Windows 専用の旧形式で周期ごとの設定項目を示す。`command` 形式でも同じ `schedule` を使う。

```yaml
jobs:
  - name: example-daily-job # ジョブ名（パス区切り文字不可、jobs 内で一意）
    enabled: true # false にすると sync 実行時に OS のスケジューラーから登録解除される
    script: C:\path\to\script.ps1 # 実行するPowerShellスクリプトの絶対パス
    args: ["-Foo", "bar"] # スクリプトへの引数(省略可)
    schedule:
      type: daily # daily | weekly | interval
      time: "09:00" # daily/weekly で必須(HH:MM, 24時間制)

  - name: example-weekly-job
    script: C:\path\to\weekly-script.ps1
    schedule:
      type: weekly
      time: "22:30"
      days: [MON, WED, FRI] # weekly で必須

  - name: example-interval-job
    script: C:\path\to\interval-script.ps1
    schedule:
      type: interval
      minutes: 30 # interval で必須(N分ごとに実行)
```

`schedule.type` ごとの必須/禁止フィールドは `automation/config.py` の `JobSchedule` でバリデーションされる
(例: `daily` に `minutes` を指定するとエラー)。

新形式は `script` / `args` を `command` に置き換える。配列の先頭は固定の実行ファイル。後続の各要素は固定文字列か、
`{trigger: job_name}` または `{trigger: started_at}` で指定する。参照は引数全体に適用される。
`started_at` は `run` の起動時刻（UTC の ISO 8601）として渡す。
設定例は [jobs.example.yaml](config/jobs.example.yaml) を参照。

- 新形式の作業ディレクトリは既定で YAML と同じディレクトリ。相対 `cwd` はそこを基準とする。
  実行ファイルにディレクトリを含む相対パスを指定した場合は `cwd` 基準。ファイル名だけを指定すると実行環境が検索する。
- `timeout_seconds` は任意の正の秒数。タイムアウト時は子プロセスをまとめて終了し、その時点までの標準出力と標準エラーを返す。
  `run` は子プロセスの終了コードを返す。起動・設定エラーは 1、タイムアウトは 124、無効・削除済みジョブのスキップは 0。
- 共通ランナー（`automation/runner/`）はトリガーにもアクションにも依存しない（`tests/runner/test_imports.py` で検査）。
  `CommandSpec` は `command`・`cwd`・`timeout_seconds` を持ち、呼び出し側が公開するトリガー項目と設定ファイルの
  ディレクトリから引数列と作業ディレクトリを解決する。`run_command` は解決済みの引数列をシェルなしで同期実行し、
  標準出力と標準エラーをバイト列で返す。`relay` は出力を親へ中継し、`save_log` は 1 ファイルに保存する。
  結果の解釈（成否・試行記録）は呼び出し側が扱う。

### 新形式への切り替え

[README の移行手順](README.md#既存の-powershell-ジョブを移行する)に、旧タスクの停止、同名での登録、復旧の手順を記載する。

新形式のコマンド・引数・作業ディレクトリ・タイムアウトの編集は次回起動から反映される。
時刻・周期の変更やジョブの登録・削除は `sync` で反映する。新形式のジョブが登録に残っていても、
対象ジョブが無効または削除済みなら次回起動時にスキップする。旧形式は PowerShell を直接登録するため、設定の変更は `sync` で反映する。

## ファイル構成

```
workflow/automation/
├── README.md                  # 概要(ローカル/クラウドでの定期実行方針)
├── AGENTS.md / CLAUDE.md        # 本ファイル
├── pyproject.toml                 # パッケージ定義 + console script (automation)
├── config/
│   ├── jobs.example.yaml            # 設定ファイルのサンプル(コピーして使う)
│   └── jobs.yaml                     # 実際の設定ファイル(gitignore対象)
├── automation/
│   ├── __init__.py
│   ├── runner/                         # トリガーにもアクションにも依存しない
│   │   ├── command.py                    # CommandSpec・TriggerArgument・resolve_argv
│   │   ├── process.py                    # run_command・RunResult・POSIX のプロセスグループ
│   │   ├── process_windows.py            # Windows の Job Object（nt のときだけ遅延 import）
│   │   └── output.py                     # RunResult の中継・ログファイル保存
│   ├── config.py                       # 設定YAMLの読み込み・バリデーション(pydantic)
│   ├── macos_launch_agent.py            # macOS の plist 管理と launchctl 操作
│   ├── windows_task.py                  # schtasks.exe とのやり取り(作成/更新/削除/一覧取得)
│   └── cli.py                            # CLIエントリポイント(Typer製。sync/run/list/help)
└── tests/
    ├── runner/                         # test_command / test_process / test_output / test_imports
    ├── test_config.py
    ├── test_cli.py
    ├── test_macos_launch_agent.py
    └── test_windows_task.py               # subprocess.run をmonkeypatchしてschtasks呼び出しを検証
```
