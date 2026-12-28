---
type: Plan Step
---

# 最後のステップ: 報告と削除の確認

手順は [plan-execution.md「完了後の後片付け」](../../../plans/guides/plan-execution.md#完了後の後片付け最後のステップ)。

## 報告事項

- [ ] `issue-to-pr` は、`workflow/` の checkout とその親しか対象にできない（プラン作成時。Step 4 で直す）
- [ ] 登録した定期ジョブの PATH は固定で、`~/.local/bin` や Homebrew の `gh`・`docker` が見つからない（レビューで判明。Step 3 で `extra_path` を足す）
- [ ] `automation` のテスト 9 件が Windows で失敗する。Step 3 の前からあり、CI は Ubuntu なので見つからない（`os.getuid` を使う macOS 用の 4 件、`?` を含むフォルダ名を作る履歴の 5 件。Step 3 で判明）
- [ ] macOS と Linux のスケジューラーから `extra_path` が効くことを、実機で確かめていない（Step 3）
- [ ] `issue-to-pr` は、API キーが無いと、ISSUE にコメントせずに終了コード 2 で止まるようになった（Step 4）

## 完了記録
