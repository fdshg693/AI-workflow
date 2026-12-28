---
type: Rough Plan
status: drafting
---

# 別の環境で使うワークフローに残っている問題 ラフプラン

## 何がしたいか（ざっくり）

`site-review`・`automation`・`claude-docker`・`issue-to-pr` を `skill-tools tools install` で入れて使えるようにしたプラン（`installable-workflows`。2026-12-28 完了）で、直さずに残したものと、確かめられなかったものを集める。`automation` の時刻トリガーに履歴と通知を足したプラン（`automation-run-history`）で残した実機確認も含む。互いに独立しているので、必要になったものから片付けてよい。

## 直すもの

- **`automation` のテスト 9 件が Windows で失敗する。** CI は Ubuntu だけなので気づけない。
  - `tests/timer/test_timer_cli.py` の `test_macos_cli_reports_adapter_failures` の 4 件: `backends/launchd.py` が使う `os.getuid` が Windows に無い。テストで差し替えるか、Windows では skip にする。
  - `tests/timer/test_timer_history.py` の 5 件: `history` のフィクスチャが `履歴 #1?` というフォルダを作るが、Windows では `?` をファイル名に使えない。SQLite の URI で特別な意味を持つ文字を確かめるための名前なので、`#` は残し、`?` は Windows 以外でだけ使う。
- **`issue-to-pr` の PR の本文が `Closes #N` だけ。** テストを実行していないことが、PR を見る人に伝わらない（`issue_to_pr/github.py` の `create_pr`）。
- **push していない失敗でも、ISSUE のコメントに作業ブランチの名前が出る。** GitHub に無いブランチを探させてしまう（`issue_to_pr/report.py` の `build_issue_comment`）。
- **`automation/config/timer.example.yaml` の `github-issue-poll` が、clone の `.venv` の Python で起動する形のまま。** インストールした `automation` で起動する例を足す。書き方は `issue-to-pr-cli` スキルの「定期実行」の例に合わせる。

## 実機で確かめるもの

使う端末は項目ごとに書く。書いていないものは、macOS か Linux の端末が要る。

- スケジューラー（LaunchAgent・systemd --user）から起動したジョブで、`extra_path` に書いたフォルダのコマンドが見つかること。スケジューラーの PATH は `/usr/bin:/bin:/usr/sbin:/sbin` だけ。
- 同じくスケジューラーから、`issue-to-pr` が PR を作るところまで進むこと。中で `gh`・`docker`・`git` を使う。Claude の費用がかかり、GitHub に PR ができるので、始める前にユーザーの了承を得る。Windows では `automation timer run` を手で起動して確かめた（1 件 $0.03 以下）。

- Windows と Linux で、`timer sync` で再同期した後のスケジューラーからの回が、`automation timer history` に「スケジューラー」の起動として残ること。確かめたのは自動テストだけ。Windows は登録する引数の `--scheduled`、Linux は `.service` の環境変数 `AUTOMATION_TIMER_SCHEDULED` で見分ける。再同期するまでは「手動」と出る。`sync` は YAML に無い登録を消すので、その端末の全ジョブを含む YAML を使う。macOS は 2026-12-28 に確認済み。

## `main` へマージした後に確かめるもの

- スキル `site-review-cli`・`automation-cli`・`issue-to-pr-cli` からリンクした GitHub の `main` の README が開け、参照先の節があること。試したときは、手元の clone のファイルに読み替えていた。
