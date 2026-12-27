---
type: Plan
status: implementing-in-progress
steps: # 上から実行順
  01-run-history: done
  02-on-change: in-progress
  99-wrap-up: todo
---

# 定期実行の履歴と失敗の通知 実装プラン - 概要

## 要件

- `automation timer run` の起動ごとに、いつ動き、どう終わったかと、その回の出力を残す。
- `automation timer history` で履歴を、`automation timer list` で最後の結果と最後に成功した時刻を見られる。
- ジョブが成功から失敗に変わったときと、失敗から直ったときに、設定したコマンドを 1 回起動する。
- 今ある `timer.yaml` と登録は、書き換えも再同期もせずにそのまま動く。

対象外:

- `agent-log-archive-upload` の失敗の原因（`infra/agent-log-archive` 側の話）。
- 動かなかった回（電源オフ、登録漏れ）の自動検知。`list` に最後の成功からの日数を出すところまでにする。
- YAML から消した、または改名したジョブの履歴の掃除。残り続けるが、1 ジョブ 100 回分までで増えない。
- 通知の手段そのもの。見本に macOS の例を 1 つ載せるだけにする。
- OS 側のログ（`~/Library/Logs/automation/`、journald）の形式と削除。今のまま残す。

## 実装ステップ

1. [01-run-history.md](01-run-history.md) — 履歴の保存と表示。これだけで役に立つので、ここで止めてもよい
2. [02-on-change.md](02-on-change.md) — 状態が変わったときのコマンド起動と、LaunchAgent からの通知の実機確認
3. [99-wrap-up.md](99-wrap-up.md) — 報告事項と完了記録

## 主要な決定事項

| 決定                                                                                        | 理由                                                                                                                                                                                                                  |
| ------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 履歴は SQLite に置き、ISSUE の試行記録とは別のファイルにする                                | 開始と終了の 2 段階の記録、複数ジョブの同時書き込み、件数での削除が要る。試行記録は「1 ISSUE = 1 回」の判定に使うので触らない                                                                                         |
| 履歴は設定なしでも残す。既定の場所は YAML と同じフォルダの `timer-history/`                 | 設定を忘れると、失敗に気づけない今の状態に戻る。`../data/` を既定にすると、YAML を別の場所に置いたとき無関係なフォルダに書く。フォルダの中に `*` だけの `.gitignore` を作り、どこに置いてもコミットされないようにする |
| 残すのはジョブごとに新しい 100 回分（`keep_runs` で変更）。ログも一緒に消す                 | 日数で切ると、1 分ごとのジョブで数万件になる。最後に成功した時刻と知らせた状態は別に持つので、古い回を消しても失われない                                                                                              |
| 通知は `timer.yaml` の全ジョブ共通の `on_change` 1 つにする（ラフの `on_failure` から変更） | ジョブごとに書くと、新しいジョブで書き忘れる。直ったときにも起動するので `failure` とは呼ばない。ジョブごとの出し分けは、渡す `job_name` を見て通知コマンド側でできる                                                 |
| 前回の結果ではなく「最後に知らせた状態」と比べる                                            | 通知コマンドが失敗したとき、次の回で自然に再送される                                                                                                                                                                  |
| 履歴や通知の失敗で、ジョブの終了コードを変えない                                            | OS のスケジューラーが見る値を今と同じに保つ。失敗は標準エラーに出す                                                                                                                                                   |

## 変更/新規ファイル一覧

### 新規

- `automation/automation/triggers/timer/history.py`
- `automation/automation/triggers/timer/notify.py`
- `automation/tests/timer/test_timer_history.py`
- `automation/tests/timer/test_timer_notify.py`

### 変更

- `automation/automation/triggers/timer/{config,fire,cli}.py`
- `automation/automation/triggers/timer/backends/{schtasks,systemd}.py`
- `automation/tests/timer/{test_timer_config,test_timer_cli,test_schtasks,test_systemd}.py`
- `automation/automation/runner/process.py`、`automation/tests/runner/test_process.py`
- `automation/config/timer.example.yaml`
- `automation/AGENTS.md`、`automation/README.md`、`docs/coding-conventions.md`

## ルール更新ポイント

- `automation/AGENTS.md`「時刻トリガー」（Step 1・2）: 設定キー、履歴の持ち方、`on_change` の条件とトリガー値、ファイルの分担
- `automation/README.md`（Step 1・2）: `history` の使い方、通知の設定例、復旧手順でまず `history` を見ること
- `docs/coding-conventions.md` の 7（Step 1）: 「状態は `data/`、ログは `logs/`」の例外として、時刻トリガーの既定の保存場所を書く

## 進め方

- **実行主体**: メインエージェントが `steps` の順に進める。どちらのステップも同じ数ファイルを触るので、分担しない。
