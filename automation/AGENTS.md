# automation — トリガーを契機にコマンドを実行する基盤

トリガー（いつ・何を契機に起動するか）と、共通ランナー（設定したコマンドの解決と実行）を持つ。何を実行するかは、各トリガーの設定 YAML に共通の書式（`CommandSpec`）で書く。インストール・登録・復旧のコマンドは [README](README.md) を参照する。

## 責務と import の向き

| 場所                          | 責務                                                                                       |
| ----------------------------- | ------------------------------------------------------------------------------------------ |
| `automation/runner/`          | `CommandSpec` の解決、シェルなしの同期実行、出力の中継・保存。結果の解釈は呼び出し側が扱う |
| `automation/triggers/<name>/` | いつ・何を契機に、どのトリガー値でコマンドを起動するか                                     |
| `automation/cli.py`           | トリガーごとの Typer を `automation <name> …` に束ねるだけ                                 |

- `runner` は automation の他のモジュールを import しない。各トリガーは `runner` と自分自身だけを import し、トリガー同士は import しない。`tests/test_import_boundaries.py` が AST で検査する。
- 実行内容（アクション）はトリガーから import せず、`command` の argv として起動する。

### CommandSpec

`command`・`cwd`・`timeout_seconds` を持つ。

- `command` の先頭は固定の実行ファイル。後続の各要素は固定文字列か `{trigger: <名前>}`。参照は引数全体に置き換わる。トリガーが公開しない名前は設定の読み込み時にエラーになる。
- `cwd` の既定は設定 YAML のあるディレクトリ。相対 `cwd` もそこを基準にする。実行ファイルにディレクトリを含む相対パスを指定した場合は `cwd` 基準、ファイル名だけなら実行環境が検索する。
- `timeout_seconds` は任意の正の秒数。タイムアウト時は子プロセスをまとめて終了し、その時点までの標準出力と標準エラーを返す。

## 時刻トリガー（`automation timer`）

設定は `config/timer.yaml`（見本は [timer.example.yaml](config/timer.example.yaml)、実ファイルは gitignore 済み）。公開するトリガー値は `job_name`（ジョブ名）と `started_at`（`run` の起動時刻、UTC の ISO 8601）。

```yaml
jobs:
  - name: example-daily-job # パス区切り文字不可、jobs 内で一意
    enabled: true # false にすると次の sync で登録解除
    command:
      [
        "/opt/homebrew/bin/python3",
        "-c",
        "print('daily')",
        { trigger: job_name },
      ]
    cwd: "作業 フォルダ" # 省略可
    timeout_seconds: 60 # 省略可
    schedule:
      type: daily # daily | weekly | interval
      time: "09:00" # daily / weekly で必須（HH:MM, 24時間制）
      # days: [MON, WED, FRI]  # weekly で必須
      # minutes: 30            # interval で必須
```

`schedule.type` ごとの必須・禁止フィールドは `config.py` の `Schedule` が検証する。

- `sync` は有効なジョブを OS のスケジューラーへ登録し、無効にしたジョブや YAML から外したジョブを登録解除する。同期には、その環境で管理する全ジョブを含む YAML を使う。スケジューラーは同期時の Python と YAML を絶対パスで参照し、`python -I -m automation.cli timer run -- <YAML> <ジョブ名>` を起動する。移動後は再同期する。
- `run` は起動のたびに YAML を読み直す。コマンド・引数・`cwd`・タイムアウトの編集は次回起動から反映され、時刻・周期・登録の変更は `sync` で反映する。終了コードは子プロセスの値、起動・設定エラーは 1、タイムアウトは 124、シグナル n による終了は 128+n、無効・削除済みジョブのスキップは 0。
- Windows は `schtasks.exe` で `\Automation\<name>` 配下を管理する。登録内容を照会しないため、有効なジョブは同期のたびに `/F` で上書きする。1 件の失敗では止めずに残りを適用する。
- macOS はログインユーザーの `gui/<uid>` に登録する。plist は `~/Library/LaunchAgents/com.fdshg693.automation.timer.<hash>.plist`、出力は `~/Library/Logs/automation/`。ジョブ名に基づくラベル、plist の管理形式、ロード済みサービスの登録元を検証して操作対象を決める。同期はロックファイルで直列化し、1 件の失敗で止める。途中で残った未ロードの plist は次の同期で修復する。

### ファイルの分担

| ファイル               | 責務                                                                        |
| ---------------------- | --------------------------------------------------------------------------- |
| `config.py`            | `Schedule`・`TimerJob`（`CommandSpec` を継承）・`TimerConfig` の読み込み    |
| `fire.py`              | 1 ジョブを探し、トリガー値を作って runner へ渡す。終了コードの変換          |
| `sync.py`              | OS の振り分け、望ましい状態と登録の差分計算（作成・更新・修復・削除）、適用 |
| `backends/__init__.py` | バックエンドの共通の型（`Change`・`Registered`・`Backend`）                 |
| `backends/schtasks.py` | Windows のタスクの登録・照会・削除                                          |
| `backends/launchd.py`  | macOS の plist 生成・検証と launchctl 操作                                  |
| `cli.py`               | `sync`・`list`・`run` の引数処理と表示                                      |

OS のバックエンドは「今の登録一覧（`registrations`）」と「1 件の作成・更新・修復・削除（`apply`）」だけを持ち、差分は `sync.plan` が決める。

## 新しいトリガーを追加する

1. `automation/triggers/<name>/` を作り、設定の読み込みで `CommandSpec.check_triggers(<公開するトリガー値>)` を呼ぶ。
2. 起動時は `CommandSpec.resolve(<トリガー値>, <設定 YAML のディレクトリ>)` の結果を `run_command` へ渡す。
3. Typer のアプリを `automation/cli.py` に `add_typer` で登録する。
4. テストは `tests/<name>/` に置き、ファイル名に `test_<name>_` の接頭辞を付ける（アンブレラは `--import-mode=importlib`）。

## テスト

アンブレラのルートで `uv run --locked pytest workflow/automation/tests`。
