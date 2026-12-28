---
type: Plan
status: implementing-in-progress
steps: # 上から実行順
  01-automation-tests-and-example: done
  02-issue-to-pr-messages: in-progress
  03-windows-scheduler-check: todo
  04-main-links: todo # main へのマージを待つ
  05-linux-scheduler-check: todo # WSL の clone の更新を待つ。最後の 1 件だけ課金あり
  99-wrap-up: todo
---

# 別の環境で使うワークフローに残っている問題 実装プラン - 概要

元のラフプラン: [rough/01-remaining-problems.md](rough/01-remaining-problems.md)

## 要件

- `automation` のテストが Windows でも全部通る。
- `issue-to-pr` の PR と ISSUE のコメントが、事実どおりに読める（テストを実行していないこと、GitHub に作業ブランチがあるかどうか）。
- `timer.yaml` の見本が、インストールした `automation` で ISSUE を監視する形になっている。
- スケジューラーからの起動と、スキルから GitHub の `main` へのリンクを、実物で確かめる。

## 実装ステップ

1. [01-automation-tests-and-example.md](01-automation-tests-and-example.md) — Windows で落ちるテスト 9 件と、`github-issue-poll` の見本を直す
2. [02-issue-to-pr-messages.md](02-issue-to-pr-messages.md) — PR の本文と、ISSUE のコメントの作業ブランチの行を直す
3. [03-windows-scheduler-check.md](03-windows-scheduler-check.md) — タスクスケジューラからの回が履歴に「スケジューラー」と残ることを確かめる
4. [04-main-links.md](04-main-links.md) — スキルから `main` へのリンクを確かめる
5. [05-linux-scheduler-check.md](05-linux-scheduler-check.md) — WSL で、起動元の記録・`extra_path`・PR の作成を確かめる
6. [99-wrap-up.md](99-wrap-up.md) — 報告事項と完了記録

ステップ 1〜3 は互いに独立している。4 はユーザーが `main` へマージした後、5 はさらに WSL の clone を更新した後に着手する。

## 主要な決定事項

| 決定                                                         | 理由                                                                                                                                                        |
| ------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Linux の確認は、この Windows 端末の WSL で行う               | Ubuntu 24.04（systemd 255）が動いていて、`gh` のログインと Docker もある（2026-12-28 に確認）。ラフプランの条件「macOS か Linux」を満たす                   |
| macOS での `extra_path` と PR の作成は、このプランに含めない | macOS の端末が要る。PR の作成は `automation/README.md` の「macOS での確認手順」に未確認として残っている。`extra_path` はそこに無いので、Step 3 で項目を足す |
| push と `main` へのマージはユーザーが行う                    | プランのルールで push は含まない。ステップ 4 の前で `paused` にして待つ                                                                                     |
| CI に Windows のジョブは足さない                             | テストを直すことだけが目的で、CI の時間と費用の判断は別の話。Windows での失敗に CI では気づけないことは残る（[99-wrap-up.md](99-wrap-up.md)）               |

## 変更/新規ファイル一覧

### 新規

なし

### 変更

- `automation/tests/timer/test_timer_cli.py`、`automation/tests/timer/test_timer_history.py`
- `automation/config/timer.example.yaml`
- `automation/README.md`
- `issue-to-pr/issue_to_pr/github.py`、`git_target.py`、`pipeline.py`、`report.py`
- `issue-to-pr/tests/test_github.py`、`test_git_target.py`、`test_pipeline.py`、`test_report.py`
- `issue-to-pr/AGENTS.md`
- `_plugin/workflow-tools/skills/issue-to-pr-cli/SKILL.md`
- `plans/isolated-verify/rough/01-initial-idea.md`

コミットのフックが、`automation`・`issue-to-pr` の `pyproject.toml` の版と、`_plugin/workflow-tools/skills/CATALOG.md` も更新する。手では直さない。

## ルール更新ポイント

- `issue-to-pr/AGENTS.md`（Step 2）: PR の本文と、作業ブランチの行を出す条件
- `automation/README.md`（Step 3・5）: 「Windows 実機の確認項目」と「Linux（WSL）での確認項目」に、確かめた項目・日付・結果。「macOS での確認手順」に、未確認の `extra_path` の項目

## 進め方

- **実行主体**: メインエージェントが `steps` の順に進める。端末の登録を変える操作と課金される操作の前に、ユーザーの了承を得る。
