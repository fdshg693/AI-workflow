---
type: Plan Step
---

# Step 2: 状態が変わったときのコマンド起動

> [01-run-history.md](01-run-history.md) の続き。

## やること

`timer.yaml` のトップレベルに `on_change` を足す。書式は `CommandSpec`。ジョブが失敗に変わったときと直ったときに、設定したコマンドを 1 回起動する。

| 最後に知らせた状態     | 今回の結果                          | 動き                    |
| ---------------------- | ----------------------------------- | ----------------------- |
| 失敗以外（初回を含む） | `failed`・`timeout`・`launch_error` | `event=failure` で起動  |
| 失敗                   | 失敗                                | 何もしない              |
| 失敗                   | `success`                           | `event=recovery` で起動 |
| 失敗以外（初回を含む） | `success`                           | 何もしない              |
| どちらでも             | `stopped`、終了の記録なし           | 何もしない              |

公開するトリガー値は `job_name`・`started_at`・`event`・`result`・`exit_code`・`log_file`。

## 読むべきファイル・実行推奨Grep

**コマンドの検証と解決を再利用するため（優先度: 高）**

- 読む: `automation/automation/runner/command.py` — `check_triggers` と `resolve`。値が `None` だとエラーになる
- 読む: `automation/automation/triggers/github_issue/config.py` の `Route` — `CommandSpec` を継承して項目を変える例

**止める処理との関係を確認するため（優先度: 高）**

- 読む: `automation/automation/triggers/timer/backends/launchd.py` の `_unload` — 停止の確認は 15 秒で期限切れになる

## 触るファイル

### 新規

- `automation/automation/triggers/timer/notify.py` — 起動するかの判定と、コマンドの起動
- `automation/tests/timer/test_timer_notify.py`

### 変更

- `automation/automation/triggers/timer/config.py` — `on_change` と、そのトリガー値の検証
- `automation/automation/triggers/timer/fire.py` — 実行時に読んだ `on_change` と開始時刻を、結果と一緒に返す。YAML を読み直すと、実行中の編集が混ざる
- `automation/automation/triggers/timer/history.py` — 最後に知らせた状態の読み書き
- `automation/automation/triggers/timer/cli.py` — 出力を中継した後に `notify` を呼ぶ
- `automation/tests/timer/{test_timer_config,test_timer_cli}.py`
- `automation/config/timer.example.yaml` — コメントにした `on_change` の例
- `automation/AGENTS.md`、`automation/README.md`

## 決定事項・注意点／落とし穴

| 決定                                                                      | 理由                                                                                                                           |
| ------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| コマンドが終了コード 0 で終わったときだけ「知らせた」と記録する           | 失敗したら、同じ状態が続く次の回で再送される                                                                                   |
| 手動の実行でも同じ条件で起動する                                          | `timer run` で通知を試せる。再同期前の Windows と Linux では定期実行も「手動」と記録されるので、手動を除くと通知が黙って止まる |
| ジョブの後に同期で起動し、`timeout_seconds` の既定を 60 秒にする          | 親が先に終わると、スケジューラーが子も止めることがある。通知コマンドが固まっても、次の回を長く妨げない                         |
| `on_change` が無いときは、状態も更新しない                                | 後から設定したとき、失敗が続いているジョブを次の回で知らせられる                                                               |
| 履歴を読み書きできないときは、失敗した回だけ起動する。`log_file` は空文字 | 前の状態が分からないので、知らせすぎる側に倒す                                                                                 |

- 通知コマンドの起動中に停止要求が来たときも、子を残さないよう `handle_sigterm` を渡す。
- 通知コマンドの失敗は、理由とその出力を標準エラーに出す。ジョブの終了コードは変えない。
- `on_change` の書き間違いは設定全体のエラーになり、全ジョブが動かなくなる。編集したら `timer list` で読めることを確かめるよう README に書く。
- 手動の成功でも `recovery` を知らせる。定期実行だけが失敗し続けるなら、次の回で `failure` が改めて届く。
- 成功と失敗を短い周期で繰り返すジョブでは、そのたびに知らせる。まず運用してみて、うるさければ別に考える。
- 見本の `osascript` では、ジョブ名をスクリプトの文字列に埋め込まず、引数として渡す。

## ルール更新ポイント

- `automation/AGENTS.md`: `on_change` の条件の表、トリガー値、`notify.py` の役割
- `automation/README.md`: macOS の通知の設定例と、試し方。通知の許可が要るなら、その手順

## 作業単位

- [x] `on_change` の設定・判定・起動とテスト
- [x] LaunchAgent から macOS の通知が出るかの実機確認と、結果に合わせた見本・AGENTS・README

確認:

- アンブレラのルートで `uv run --locked pytest workflow/automation/tests`。表の各行、通知コマンドの失敗後の再送、履歴が書けないときを含める。
- 実機確認は、使い捨ての LaunchAgent を 1 つ、`automation` の管理外のラベルで登録し、使い捨ての YAML を渡した `timer run` を起動する。そのジョブを失敗させ、`on_change` から `osascript` を呼ぶ（本番と同じ経路）。`timer sync` は、YAML に無い既存のジョブを消すので使わない。通知が画面に出たかはユーザーに見てもらい、終わったら登録と plist を消す。
- 通知が出ないときは、ダイアログ表示など別の例に変える。`on_change` の作りは変わらない。
- 手元の `timer.yaml` に `on_change` を書くかは、確認の結果を見せてからユーザーに決めてもらう。

## 進め方

- **実行主体**: メインエージェント。実機確認は、画面を見てもらえるときにユーザーと一緒に行う。
