---
type: Plan Step
---

# Step 1: 履歴の保存と表示

## やること

`timer run` の起動ごとに記録とログを残し、`timer history` と `timer list` で見られるようにする。

- 1 回分の記録: ジョブ名、起動元（スケジューラーか手動か）、開始と終了の時刻（UTC）、結果、終了コード、ログのファイル名。
- 結果は `success`・`failed`・`timeout`・`launch_error`・`stopped` の 5 つ。
- `timer history <YAML> [ジョブ名] [--limit N]`: 新しい順に、端末のローカル時刻で表示する。既定は 20 件。ログのパスも出す。
- `timer list`: 今の表示の後ろに、最後の結果と、最後に成功した時刻（何日前か）とその起動元を足す。

## 読むべきファイル・実行推奨Grep

**記録を差し込む場所を確認するため（優先度: 高）**

- 読む: `automation/automation/triggers/timer/fire.py`、`cli.py` の `run` — 終了コードの変換と、出力の中継の順番
- 読む: `automation/automation/runner/process.py` の `_run_posix` — SIGTERM で止めたときに返る値。子が自分で SIGTERM により終わったときと同じ値になる
- 読む: `automation/automation/runner/output.py` の `save_log` — 再利用するログの保存

**登録の形式を壊さないため（優先度: 高）**

- 読む: `automation/automation/triggers/timer/backends/systemd.py` の `_read_service`・`build_units`、`launchd.py` の `_read_plist` — 起動引数が管理形式と一致しないとエラーになる
- Grep: `timer run --|Environment=PATH` を `automation/tests/timer/` で — 登録内容を固定しているテスト

**書き方をそろえるため（優先度: 中）**

- 読む: `automation/automation/triggers/github_issue/attempts.py`、`config.py` — SQLite の扱いと、相対パスの解決
- 読む: `automation/tests/test_import_boundaries.py` — 時刻トリガーから `github_issue` は import できない

## 触るファイル

### 新規

- `automation/automation/triggers/timer/history.py` — 記録・読み出し・古い回の削除
- `automation/tests/timer/test_timer_history.py`

### 変更

- `automation/automation/runner/process.py` — `RunResult` に、停止要求で止めたかを示す項目を足す
- `automation/tests/runner/test_process.py`
- `automation/automation/triggers/timer/config.py` — トップレベルに `history_dir` と `keep_runs`（正の整数、既定 100）
- `automation/automation/triggers/timer/fire.py` — 実行の前後で記録し、ログを保存する
- `automation/automation/triggers/timer/cli.py` — `history` の追加、`list` の表示、起動元の判定
- `automation/automation/triggers/timer/backends/schtasks.py` — 登録する引数に、隠しオプション `--scheduled` を足す
- `automation/automation/triggers/timer/backends/systemd.py` — `.service` に、起動元を示す環境変数の行を足す
- `automation/tests/timer/{test_timer_config,test_timer_cli,test_schtasks,test_systemd}.py`
- `automation/config/timer.example.yaml` — `history_dir: ../data/timer` と `keep_runs`
- `automation/AGENTS.md`、`automation/README.md`、`docs/coding-conventions.md`

## 決定事項・注意点／落とし穴

| 決定                                                                                            | 理由                                                                                                                                                                          |
| ----------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 開始を先に書き、終わったら同じ行を更新する                                                      | 途中で強制終了された回も残る。終了の無い行は「終了の記録なし（実行中か中断）」と表示する                                                                                      |
| ジョブごとの「最後に成功した時刻」は、回の記録とは別の表に持つ                                  | 100 回以上失敗が続いても消えない。Step 2 の「最後に知らせた状態」も同じ表に置く                                                                                               |
| ログの名前は回の番号と時刻で作り、ジョブ名を入れない。DB にはファイル名だけを書く               | ジョブ名には Windows のファイル名に使えない文字が入りうる。履歴のフォルダを移しても読める                                                                                     |
| `LaunchAgent` の停止要求で止めた回は `stopped` とし、失敗と分ける                               | 再同期やログアウトで止まっただけで、ジョブの失敗ではない。終了コードでは、子が自分で SIGTERM により終わった失敗と区別できないので、`RunResult` の項目で見分ける               |
| 起動元は、macOS は既存の `--launch-agent`、Windows は `--scheduled`、Linux は環境変数で見分ける | systemd と launchd は起動引数を厳密に照合するので、引数を足すと既存の登録がエラーになる。環境変数の行なら、次の `sync` で通常の「更新」になる。Windows は登録内容を照合しない |
| 記録やログの書き込みに失敗しても、ジョブは実行し、終了コードも変えない                          | 履歴のためにジョブを止めない。`OSError` と `sqlite3.Error` の両方を捕まえ、標準エラーに出す                                                                                   |

- `list` と `history` は読むだけにし、フォルダや DB を作らない。まだ無ければ「履歴なし」、壊れていて読めなければ警告を出し、`list` は登録の状態を出し続ける。
- Windows と Linux は、再同期するまでスケジューラーの起動も「手動」と表示される。README に書く。
- 設定 YAML 自体が読めないときは、履歴の場所も分からないので記録できない。今と同じく終了コード 1 と標準エラーだけになる。README に書く。
- 無効・削除済みのジョブのスキップは記録しない。
- 出力の中継（`relay`）は残す。履歴のログと OS 側のログの両方に出る。
- ログにはジョブの出力がそのまま入る。履歴のフォルダを作るときに、中に `*` だけの `.gitignore` も作る。
- この Mac の LaunchAgent は、このリポジトリのコードを直接読む。`timer run` を変えて保存した時点で、毎日 14:00 のジョブも新しいコードで動く。壊れた状態で 14:00 をまたがない。
- ジョブが終わってから記録を書くまでの間に停止要求が来ると、その回は「終了の記録なし」になる。短い間なので許容する。
- Linux の環境変数は子にも引き継がれる。読んだらすぐ消し、ジョブの中から呼んだ `timer run` が「スケジューラー」と記録されないようにする。
- 手動では成功し、定期実行では PATH の違いで失敗することがある。`list` に最後の成功の起動元を出すのはこのため。
- Windows の `/TR` の上限は 262 文字（[schtasks create](https://learn.microsoft.com/en-us/windows-server/administration/windows-commands/schtasks-create)）。`--scheduled` で伸びるのは 12 文字で、ふつうのパスなら収まるので、この名前にする。

## ルール更新ポイント

- `automation/AGENTS.md`: 設定キー、履歴の表とログ、結果の 5 種類、`history.py` の役割。`cli.py` の行に `history` を足す
- `automation/README.md`: `history` の使い方と、macOS・Linux の復旧手順で最初に `history` を見ること。再同期が要る条件
- `docs/coding-conventions.md` の 7: 既定の保存場所の例外

## 作業単位

- [x] 設定キーと `history.py`（記録・読み出し・削除・フォルダ内の `.gitignore`）とテスト
- [x] `timer run` からの記録とログの保存、停止要求の区別、起動元の判定（バックエンド 2 つの変更を含む）
- [ ] `timer history` と `timer list` の表示
- [ ] 見本・AGENTS・README・コーディング規約

確認:

- アンブレラのルートで `uv run --locked pytest workflow/automation/tests`（2026-12-27 の着手前は 206 件成功、1 件スキップ）。
- この Mac で、設定も登録も変えずに `sync --dry-run` が「変更はありません」のままであること。
- 使い捨ての YAML で、成功・失敗・タイムアウト・起動エラーを手動で 1 回ずつ動かし、`history` の表示を見る。
- 次の 14:00 の回の後に、`agent-log-archive-upload` がスケジューラーの起動として残ること。待つ間に Step 2 へ進んでよい。

## 進め方

- **実行主体**: メインエージェント。Windows と Linux は、この Mac ではテストまでとし、実機の確認が残ることを報告事項に書く。
