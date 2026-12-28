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
- [ ] Windows の既定の Git 設定では、`issue-to-pr` の差分の適用が必ず失敗していた。`claude-docker` を直した（Step 5）
- [ ] `issue-to-pr` を macOS と Linux のスケジューラーから起動することは、試していない（Step 5）
- [ ] テスト用の `fdshg693/issue-to-pr-trial`（PR 2 件・ブランチ 2 本）と一時フォルダの片付けを、ユーザーに確かめる（Step 5）
- [ ] `issue-to-pr` の改善の候補: PR の本文が `Closes #N` だけで、テストを実行していないことが分からない。push していない失敗でも、ISSUE のコメントに作業ブランチの名前が出る（Step 5）
- [ ] `timer.example.yaml` の `github-issue-poll` は clone の `.venv` の Python で起動する形のまま。インストールした `automation` で起動する例が無い（Step 5）

## 完了記録
