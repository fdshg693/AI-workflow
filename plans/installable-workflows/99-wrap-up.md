---
type: Plan Step
---

# 最後のステップ: 報告と削除の確認

手順は [plan-execution.md「完了後の後片付け」](../../../plans/guides/plan-execution.md#完了後の後片付け最後のステップ)。

## 報告事項

- [ ] `issue-to-pr` は、`workflow/` の checkout とその親しか対象にできない（プラン作成時。Step 4 で直す）
- [ ] 登録した定期ジョブの PATH は固定で、`~/.local/bin` や Homebrew の `gh`・`docker` が見つからない（レビューで判明。Step 3 で `extra_path` を足す）

## 完了記録
