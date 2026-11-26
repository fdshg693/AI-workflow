# schedule — 設定ファイル駆動のWindowsタスクスケジューラ同期CLI

設定ファイル(YAML)にPowerShellスクリプトや固定コマンドの定期実行内容を宣言し、`ai-schedule sync` を実行すると
Windowsタスクスケジューラの状態がその内容に一致するよう同期される(作成・更新・削除)。

- ジョブの有効/無効・スケジュール変更は設定ファイル(`config/jobs.yaml`)の編集のみで行う。
- 実際にタスクスケジューラへ反映するには、編集後に `ai-schedule sync` を実行する。
- 設定ファイルが唯一の正(source of truth): `enabled: false` にしたジョブ、または設定ファイルから
  削除したジョブは、次回 `sync` 実行時にタスクスケジューラからも削除される。
- タスクは Windows タスクスケジューラの `\AI-Schedule\<job名>` フォルダ配下にまとめて登録される
  (このフォルダ配下だけを対象に同期するため、他のツールが登録したタスクには影響しない)。
- 内部実装は `schtasks.exe` を `subprocess` 経由で呼び出すだけで、pywin32等の追加依存は使わない。

## セットアップ

リポジトリルートで `uv sync` 済みであること。アンブレラでは `issue-agent` のパス依存として本パッケージが入る。

```bash
cp workflow/schedule/ai-schedule/config/jobs.example.yaml workflow/schedule/ai-schedule/config/jobs.yaml
# config/jobs.yaml を編集して実行内容とスケジュールを指定する
```

## 使い方

CLIは[Typer](https://typer.tiangolo.com/)製。

```bash
# コマンド一覧・ヘルプを表示
uv run ai-schedule --help
uv run ai-schedule help

# 設定ファイルの内容にタスクスケジューラを同期する(作成/更新/削除)
uv run ai-schedule sync workflow/schedule/ai-schedule/config/jobs.yaml

# 実際には変更せず、実行予定の操作だけ確認する
uv run ai-schedule sync workflow/schedule/ai-schedule/config/jobs.yaml --dry-run

# 設定ファイルのジョブ一覧と、タスクスケジューラへの現在の登録状況を表示する
uv run ai-schedule list workflow/schedule/ai-schedule/config/jobs.yaml

# 設定を読み直して有効なジョブを一度だけ実行する
uv run ai-schedule run workflow/schedule/ai-schedule/config/jobs.yaml example-fixed-command
```

グローバルCLIとして使う場合は `uv tool install --editable workflow/schedule/ai-schedule` でエディタブルインストールする。

`sync` はWindows標準の `schtasks.exe` を呼び出すため、対象スクリプトを実行できる権限を持つユーザーで
実行すること(管理者権限のスクリプトを登録する場合は管理者権限のシェルから `sync` を実行する)。

新形式のタスクは `sync` を実行した環境の Python と設定 YAML を絶対パスで参照する。タスクの実行ユーザーには
Python 環境・設定・実行ファイル・作業ディレクトリへのアクセスが必要。Python 環境や設定 YAML の場所を変更した場合は再度 `sync` する。

## 設定ファイル(`config/jobs.yaml`)のフォーマット

```yaml
jobs:
  - name: example-daily-job # タスク名(パス区切り文字不可、jobs内で一意)
    enabled: true # false にすると sync 実行時にタスクスケジューラから削除される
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

`schedule.type` ごとの必須/禁止フィールドは `ai_schedule/config.py` の `JobSchedule` でバリデーションされる
(例: `daily` に `minutes` を指定するとエラー)。

新形式は `script` / `args` を `command` に置き換える。配列の先頭は固定の実行ファイル。後続の各要素は固定文字列か、
`{trigger: job_name}` または `{trigger: started_at}` で指定する。参照は引数全体に適用される。
`started_at` は `run` の起動時刻（UTC の ISO 8601）として渡す。
設定例は [jobs.example.yaml](config/jobs.example.yaml) を参照。

- 新形式の作業ディレクトリは既定で YAML と同じディレクトリ。相対 `cwd` はそこを基準とする。
  実行ファイルにディレクトリを含む相対パスを指定した場合は `cwd` 基準。ファイル名だけを指定すると実行環境が検索する。
- `timeout_seconds` は任意の正の秒数。タイムアウト時は子プロセスをまとめて終了し、その時点までの標準出力と標準エラーを返す。
  `run` は子プロセスの終了コードを返す。起動・設定エラーは 1、タイムアウトは 124、無効・削除済みジョブのスキップは 0。
- 共通ランナーの `resolve_argv` には呼び出し側が公開するトリガー項目を渡す。`run_command` は解決済みの引数列を
  シェルなしで同期実行し、標準出力と標準エラーをバイト列で返す。出力の保存や結果の解釈は呼び出し側が扱う。

### 新形式への切り替え

[README の移行手順](README.md#既存の-powershell-ジョブを移行する)に、旧タスクの停止、同名での登録、復旧の手順を記載する。

新形式のコマンド・引数・作業ディレクトリ・タイムアウトの編集は次回起動から反映される。
時刻・周期の変更やタスクの登録・削除は `sync` で反映する。新形式のタスクが登録に残っていても、
対象ジョブが無効または削除済みなら次回起動時にスキップする。旧形式は PowerShell を直接登録するため、設定の変更は `sync` で反映する。

## ファイル構成

```
workflow/schedule/ai-schedule/
├── README.md                  # 概要(ローカル/クラウドでの定期実行方針)
├── AGENTS.md / CLAUDE.md        # 本ファイル
├── pyproject.toml                 # パッケージ定義 + console script (ai-schedule)
├── config/
│   ├── jobs.example.yaml            # 設定ファイルのサンプル(コピーして使う)
│   └── jobs.yaml                     # 実際の設定ファイル(gitignore対象)
├── ai_schedule/
│   ├── __init__.py
│   ├── config.py                       # 設定YAMLの読み込み・バリデーション(pydantic)
│   ├── runner.py                       # 引数解決、コマンド実行と結果
│   ├── _windows_process.py             # Windows のプロセスツリー管理
│   ├── windows_task.py                  # schtasks.exe とのやり取り(作成/更新/削除/一覧取得)
│   └── cli.py                            # CLIエントリポイント(Typer製。sync/run/list/help)
└── tests/
    ├── test_config.py
    ├── test_runner.py
    ├── test_cli.py
    └── test_windows_task.py               # subprocess.run をmonkeypatchしてschtasks呼び出しを検証
```
