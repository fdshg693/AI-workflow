---
type: Plan Step
---

# 最後のステップ: 報告と削除の確認

[00-overview.md](00-overview.md) の最後のステップ。手順は [plan-execution.md「完了後の後片付け」](../../../plans/guides/plan-execution.md#完了後の後片付け最後のステップ)。

## 報告事項

- [x] CI は Ubuntu だけなので、Windows でだけ落ちるテストには今後も気づけない（プラン作成時） → 報告のみ（CI に Windows を足すかは、費用と時間の判断として別に決める）
- [x] WSL の定期ジョブ `agent-log-archive-upload` は、呼び出すスクリプトが無くなり、2026-12-28 から毎回失敗している（Step 5 の更新より前から）。替えるか消すかは WSL 側で決める（Step 5） → 報告のみ（端末の `timer.yaml` の話で、リポジトリの変更は要らない。macOS では `agent-logs-push` に替えた）
- [x] WSL の `gh` は 2.45 で、`automation issue` が動かない。`issue-to-pr-cli` スキルの前提条件にも、`gh` 2.48 以上の確認が無い（Step 5） → 確認はこのプランでスキルに足した（ラベルから起動する前の確認）。WSL の `gh` の更新は報告のみ
- [x] テスト用リポジトリ `issue-to-pr-trial` に、PR #5 とブランチ `issue-agent/issue-2` が残っている（Step 5） → 報告のみ（2026-12-29 に PR が開いたままなのを確認。閉じるかはユーザーが決める）
- [x] macOS の LaunchAgent から、`extra_path` と `issue-to-pr` の PR の作成を確かめていない（プラン作成時。対象外にした。README の「macOS での確認手順」に項目を残す） → 報告のみ（macOS の端末が要る。項目は README に残る）

## 完了記録

- **完了範囲**: `automation` のテストを Windows で通るようにし、`timer.yaml` の見本をインストールした `automation` の形にした。`issue-to-pr` の PR の本文と ISSUE のコメントを事実どおりにした。スケジューラーからの起動は Windows と WSL で、スキルから `main` へのリンクは GitHub で確かめた。
- **検証結果**: 2026-12-29 に Windows で自動テストを流し、`automation` は 237 件が合格・61 件が skip、`issue-to-pr` は 122 件が合格、失敗は無い。実機の確認は [Step 3](03-windows-scheduler-check.md)・[Step 5](05-linux-scheduler-check.md)、リンクは [Step 4](04-main-links.md) の調査結果のとおり。macOS の `extra_path` と PR の作成は確かめていない。
- **計画との差分**: `automation issue` に `gh` 2.48 以上が要ると分かり（Step 5）、`automation/README.md` と `issue-to-pr-cli` スキルに書いた。
