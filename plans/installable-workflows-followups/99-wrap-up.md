---
type: Plan Step
---

# 最後のステップ: 報告と削除の確認

[00-overview.md](00-overview.md) の最後のステップ。手順は [plan-execution.md「完了後の後片付け」](../../../plans/guides/plan-execution.md#完了後の後片付け最後のステップ)。

## 報告事項

- [ ] CI は Ubuntu だけなので、Windows でだけ落ちるテストには今後も気づけない（プラン作成時）
- [ ] WSL の定期ジョブ `agent-log-archive-upload` は、clone を更新すると失敗し始める恐れがある（プラン作成時）
- [ ] macOS の LaunchAgent から、`extra_path` と `issue-to-pr` の PR の作成を確かめていない（プラン作成時。対象外にした。README の「macOS での確認手順」に項目を残す）

## 完了記録
