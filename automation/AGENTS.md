# automation — トリガーを契機にコマンドを実行する基盤

トリガー（いつ・何を契機に起動するか）と、共通ランナー（設定したコマンドの解決と実行）を持つ。何を実行するかは、各トリガーの設定 YAML に共通の書式（`CommandSpec`）で書く。インストール・登録・復旧のコマンドは [README](README.md) を参照する。

## 責務と import の向き

| 場所                          | 責務                                                                                       |
| ----------------------------- | ------------------------------------------------------------------------------------------ |
| `automation/runner/`          | `CommandSpec` の解決、シェルなしの同期実行、出力の中継・保存。結果の解釈は呼び出し側が扱う |
| `automation/triggers/<name>/` | いつ・何を契機に、どのトリガー値でコマンドを起動するか                                     |
| `automation/cli.py`           | トリガーごとの Typer を `automation <name> …` に束ね、`init` を足す                        |
| `automation/setup.py`         | `automation init`。見本を写すだけで、同期はしない                                          |

- `runner` は automation の他のモジュールを import しない。各トリガーは `runner` と自分自身だけを import し、トリガー同士は import しない。`tests/test_import_boundaries.py` が AST で検査する。
- 実行内容（アクション）はトリガーから import せず、`command` の argv として起動する。

### CommandSpec

`command`・`cwd`・`timeout_seconds` を持つ。

- `command` の先頭は固定の実行ファイル。後続の各要素は固定文字列か `{trigger: <名前>}`。参照は引数全体に置き換わる。トリガーが公開しない名前は設定の読み込み時にエラーになる。
- `cwd` の既定は設定 YAML のあるディレクトリ。相対 `cwd` もそこを基準にする。実行ファイルにディレクトリを含む相対パスを指定した場合は `cwd` 基準、ファイル名だけなら実行環境が検索する。
- `timeout_seconds` は任意の正の秒数。タイムアウト時は子プロセスをまとめて終了し、その時点までの標準出力と標準エラーを返す。ISSUE トリガーの route では必須。

## 設定の場所

- **設定は自動で探さない。** どのコマンドも YAML のパスを必ず受け取る。`sync` は YAML に無い登録を消すので、違う YAML を拾うと、動いているジョブが消える。
- 別の環境では `automation init` が `~/.config/automation/timer.yaml` を、`automation init --issue` が同じ場所に `github-issue.yaml` を作る。ほかの標準の場所（`~/.config/automation/`・clone の `config/`）に同じ名前の YAML があれば知らせる。
- 見本の記録とログの場所は、YAML と同じフォルダの `data/` の下にする。`../data` のように外を指すと、`~/.config/` に写したときに無関係なフォルダへ書く。clone の中では `.gitignore` の `data/` が効く。

## 時刻トリガー（`automation timer`）

設定は `config/timer.yaml`（見本は [timer.example.yaml](config/timer.example.yaml)、実ファイルは gitignore 済み）。公開するトリガー値は `job_name`（ジョブ名）と `started_at`（`run` の起動時刻、UTC の ISO 8601）。

```yaml
history_dir: data/timer # 省略可。既定は timer-history。相対パスは YAML のフォルダ基準
keep_runs: 100 # 省略可。ジョブごとに残す回数
extra_path: ["~/.local/bin"] # 省略可。ジョブと on_change の PATH の先頭に加える。絶対パスか ~/ で始まるパス
on_change: # 省略可。ジョブが失敗に変わったときと直ったときに起動する（CommandSpec）
  command: ["/path/to/notify", { trigger: job_name }, { trigger: event }]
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

- `sync` は有効なジョブを OS のスケジューラーへ登録し、無効にしたジョブや YAML から外したジョブを登録解除する。同期には、その環境で管理する全ジョブを含む YAML を使う。スケジューラーは同期時の Python と YAML を絶対パスで参照し、`python -I -m automation.cli timer run -- <YAML> <ジョブ名>` を起動する（macOS は `--launch-agent`、Windows は `--scheduled` が `--` の前に付く）。移動後は再同期する。
- `run` は起動のたびに YAML を読み直す。コマンド・引数・`cwd`・タイムアウトの編集は次回起動から反映され、時刻・周期・登録の変更は `sync` で反映する。終了コードは子プロセスの値、起動・設定エラーは 1、タイムアウトは 124、シグナル n による終了は 128+n、無効・削除済みジョブのスキップは 0。
- `extra_path` は OS の登録に入れず、`run` のたびに YAML から足す。登録の内容を変えると、launchd と systemd の照合に触り、再同期も要るため。実行ファイルの検索にも効くよう、`runner` が自分の PATH を実行の間だけ変える（Windows の検索は、子に渡す環境ではなく親の PATH を見る）。
- Windows は `schtasks.exe` で `\Automation\<name>` 配下を管理する。登録内容を照会しないため、有効なジョブは同期のたびに `/F` で上書きする。1 件の失敗では止めずに残りを適用する。
- macOS はログインユーザーの `gui/<uid>` に登録する。plist は `~/Library/LaunchAgents/com.fdshg693.automation.timer.<hash>.plist`、出力は `~/Library/Logs/automation/`。ジョブ名に基づくラベル、plist の管理形式、ロード済みサービスの登録元を検証して操作対象を決める。同期はロックファイルで直列化し、1 件の失敗で止める。途中で残った未ロードの plist は次の同期で修復する。
- Linux（WSL を含む）は systemd のユーザーインスタンス（`systemctl --user`）に登録する。ユニットは `~/.config/systemd/user/automation-timer-<hash>.service` と `.timer`（`<hash>` はジョブ名の SHA-256）、出力は journald。`.service` の管理形式（`ExecStart=` の起動引数）と、読み込み元（`FragmentPath`）が置いたファイルであることを検証して操作対象を決める。差分は生成したユニットファイルの内容との比較で決める。`daily`/`weekly` は `Persistent=true`。削除時は状態ファイル `~/.local/share/systemd/timers/stamp-<unit>.timer` も消す。同期はロックファイルで直列化し、1 件の失敗で止める。途中で残ったユニットは次の同期で修復する。root での実行と、ユーザーマネージャーに接続できない環境は拒否する。

### 実行履歴

`run` の起動ごとに、`history_dir` の `history.db`（SQLite）へ記録し、出力を `<回の番号>-<UTC 時刻>.log` に保存する。設定が無くても残す。

- 結果は 5 種類。`success`（終了コード 0）、`failed`（それ以外の終了）、`timeout`、`launch_error`（起動できない）、`stopped`（LaunchAgent の停止要求で止めた。ジョブの失敗とは分ける）。
- 開始を先に書き、終了時に同じ行を更新する。終了の無い行は「終了の記録なし（実行中か中断）」と表示する。
- `runs` は回ごとの記録で、ジョブごとに新しい `keep_runs` 回だけ残し、古い回はログと一緒に消す。`jobs` はジョブごとの最後の成功と最後に知らせた状態で、古い回を消しても残る。
- 起動元（スケジューラーか手動か）は、macOS は `--launch-agent`、Windows は `--scheduled`、Linux は `.service` の環境変数 `AUTOMATION_TIMER_SCHEDULED` で見分ける。launchd と systemd は起動引数を管理形式として照合するので、引数を足すと既存の登録がエラーになる。環境変数は `run` が読んですぐ消し、子に渡さない。
- 履歴やログを書けなくても、ジョブは実行し、終了コードも変えない。失敗は標準エラーに出す。
- 設定を読めない回と、無効・削除済みでスキップした回は記録しない。
- `list` と `history` は読むだけで、フォルダや DB を作らない。`history_dir` を新しく作るときは、中に `*` だけの `.gitignore` も作る。既にあるフォルダには作らない。

### 状態が変わったときの起動（`on_change`）

全ジョブ共通のコマンドを、ジョブの後に同期で起動する。前回の結果ではなく「最後に知らせた状態」と比べる。

| 最後に知らせた状態     | 今回の結果                          | 動き                    |
| ---------------------- | ----------------------------------- | ----------------------- |
| 失敗以外（初回を含む） | `failed`・`timeout`・`launch_error` | `event=failure` で起動  |
| 失敗                   | 失敗                                | 何もしない              |
| 失敗                   | `success`                           | `event=recovery` で起動 |
| 失敗以外（初回を含む） | `success`                           | 何もしない              |
| どちらでも             | `stopped`、終了の記録なし           | 何もしない              |

- 公開するトリガー値は `job_name`・`started_at`・`event`・`result`（上の「実行履歴」の結果）・`exit_code`・`log_file`（その回のログの絶対パス。残せなかったら空文字）。
- `timeout_seconds` の既定は 60 秒。`cwd` の扱いは `CommandSpec` と同じ。
- コマンドが終了コード 0 で終わったときだけ「知らせた」と記録する。失敗したら、理由と出力を標準エラーに出し、同じ状態が続く次の回で再送する。ジョブの終了コードは変えない。
- 手動の `run` でも同じ条件で起動する。
- `on_change` が無い間は状態も更新しない。後から足すと、失敗が続いているジョブを次の回で知らせる。
- 履歴を読み書きできない回は前の状態が分からないので、失敗なら毎回起動し、成功なら何もしない。

### ファイルの分担

| ファイル               | 責務                                                                                 |
| ---------------------- | ------------------------------------------------------------------------------------ |
| `config.py`            | `Schedule`・`TimerJob`（`CommandSpec` を継承）・`OnChange`・`TimerConfig` の読み込み |
| `fire.py`              | 1 ジョブを探し、トリガー値を作って runner へ渡す。終了コードの変換、履歴への記録     |
| `history.py`           | 実行履歴の記録・読み出し・古い回の削除                                               |
| `notify.py`            | `on_change` を起動するかの判定と起動、知らせた状態の記録                             |
| `sync.py`              | OS の振り分け、望ましい状態と登録の差分計算（作成・更新・修復・削除）、適用          |
| `backends/__init__.py` | バックエンドの共通の型（`Change`・`Registered`・`Backend`）                          |
| `backends/schtasks.py` | Windows のタスクの登録・照会・削除                                                   |
| `backends/launchd.py`  | macOS の plist 生成・検証と launchctl 操作                                           |
| `backends/systemd.py`  | Linux のユニットファイル生成・検証と `systemctl --user` 操作                         |
| `cli.py`               | `sync`・`list`・`run`・`history` の引数処理と表示                                    |

OS のバックエンドは「今の登録一覧（`registrations`）」と「1 件の作成・更新・修復・削除（`apply`）」だけを持ち、差分は `sync.plan` が決める。

## ISSUE トリガー（`automation issue`）

設定は `config/github-issue.yaml`（見本は [github-issue.example.yaml](config/github-issue.example.yaml)、実ファイルは gitignore 済み）。公開するトリガー値は次の 3 つ。

| トリガー値     | 内容                                                    |
| -------------- | ------------------------------------------------------- |
| `repository`   | 監視するリポジトリ（`owner/repo`、設定の `repository`） |
| `issue_number` | 起動対象の ISSUE 番号                                   |
| `label`        | その route のラベル（例: `tool:claude-code`）           |

- `automation issue poll --config <yaml>` が 1 周期だけ処理して終了する。周期の起動はタイマーのジョブに任せる（見本は `timer.example.yaml` の `github-issue-poll`）。
- 1 周期の流れ: routes の順にラベルで open の ISSUE を検索する → ラベルを最後に付けたユーザーを認可する（`allowed_logins`、空なら collaborator）→ 未認可なら飛ばす（試行記録は作らない）→ 試行開始を原子的に記録する → route の `CommandSpec` を runner で同期実行する → 終了コード・ログ・タイムアウトを記録する。
- 試行記録は ISSUE 番号がキーで、1 ISSUE につき 1 回だけ起動する。複数のラベルが付いていても、routes の先頭に近い route だけが起動する。
- `poll --dry-run`（下見）は、本番と同じ関数（番号の検証・認可・試行済み）で判定し、起動も記録もしない。試行の記録は読むだけで開き、フォルダや DB を作らない。本番と違い、上限に達した後も残りの ISSUE と route を判定する（起動する ISSUE は変わらない）。起動する・試行済み・上限と決まった ISSUE は後の route では出さず、未認可はラベルごとに出す。判定を変えるときは、本番と下見の両方に効く所で変える。
- ISSUE の検索は `gh issue list` の既定のままで、1 つのラベルにつき新しい 30 件までしか返らない。試行済みで open のままの ISSUE が 30 件を超えると、それより古い ISSUE は起動されない。下見も同じ検索を使う。
- `max_issues_per_cycle` は起動を試みた件数で数える。未認可や試行済みの ISSUE は数えない。
- GitHub は読み取りだけを行う（`gh issue list`、`gh api` の events と collaborators）。コメントやラベルの書き込みはしない。未対応ラベルへの返信もない。ラベルの意味は route の先のアクションが決める。
- 1 つの設定は 1 つのリポジトリを監視する。複数のリポジトリは設定ファイルを分け、timer のジョブを増やす。試行記録の DB（`state_db_path`）もリポジトリごとに分ける。ISSUE 番号だけをキーにしているため、同じ DB を複数のリポジトリで共有すると衝突する。
- 相対パス（`state_db_path`・`log_dir`・route の `cwd`）は設定ファイルのディレクトリ基準。
- ログは `log_dir/issue-<番号>-<UTC 時刻>.log` に標準出力と標準エラーを保存する。試行記録は `automation issue attempts list --config <yaml>` で新しい順に一覧し、1 件の確認と再試行の許可は `attempts show|reset --config <yaml> <番号>` で行う。`list` は読むだけで、フォルダや DB を作らない（DB が無ければ 0 件）。`attempts show` と `reset` は、DB が無いとフォルダと DB を作る。

### ISSUE トリガーのタイムアウトの関係

次の順に長くする。

1. route の `timeout_seconds` は、起動先のアクションの全体のタイムアウトより長くする。超えると結果が記録されないまま打ち切られる。`timeout_seconds` は route ごとに必須。
2. timer ジョブの `timeout_seconds` は、最も長い route の `timeout_seconds` × `max_issues_per_cycle` より長くし、gh の呼び出し（1 回最大 35 秒）の分の余裕も足す。timer 側が先に打ち切ると、route のコマンドは別のプロセスグループで動いているため、後始末と試行結果の記録が途中で止まる。

### ISSUE トリガーのファイル分担

| ファイル       | 責務                                                                                                 |
| -------------- | ---------------------------------------------------------------------------------------------------- |
| `config.py`    | `Route`（`CommandSpec` を継承し、`label` と必須の `timeout_seconds`）・`GithubIssueConfig`・読み込み |
| `github.py`    | `gh` 呼び出し（読み取りだけ）。共通の `_run_gh` と `GitHubError`                                     |
| `authorize.py` | ラベル付与者の認可                                                                                   |
| `attempts.py`  | SQLite の試行記録（スキーマは旧 issue-agent と同じ。既存の `state.db` を引き継げる）                 |
| `poll.py`      | 1 周期の検知 → 認可 → 試行記録 → runner での起動 → 結果の記録。同じ判定を使う下見                    |
| `cli.py`       | `poll`（`--dry-run`）・`attempts` の `list`・`show`・`reset`                                         |

## 新しいトリガーを追加する

1. `automation/triggers/<name>/` を作り、設定の読み込みで `CommandSpec.check_triggers(<公開するトリガー値>)` を呼ぶ。
2. 起動時は `CommandSpec.resolve(<トリガー値>, <設定 YAML のディレクトリ>)` の結果を `run_command` へ渡す。
3. Typer のアプリを `automation/cli.py` に `add_typer` で登録する。
4. テストは `tests/<name>/` に置き、ファイル名に `test_<name>_` の接頭辞を付ける（アンブレラは `--import-mode=importlib`）。

## テスト

アンブレラのルートで `uv run --locked pytest workflow/automation/tests`。
