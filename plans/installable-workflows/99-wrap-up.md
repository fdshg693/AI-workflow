---
type: Plan Step
---

# 最後のステップ: 報告と削除の確認

手順は [plan-execution.md「完了後の後片付け」](../../../plans/guides/plan-execution.md#完了後の後片付け最後のステップ)。

## 報告事項

- [x] `issue-to-pr` は、`workflow/` の checkout とその親しか対象にできない（プラン作成時。Step 4 で直す） → 対応済み（Step 4）
- [x] 登録した定期ジョブの PATH は固定で、`~/.local/bin` や Homebrew の `gh`・`docker` が見つからない（レビューで判明。Step 3 で `extra_path` を足す） → 対応済み（Step 3）
- [x] `automation` のテスト 9 件が Windows で失敗する。Step 3 の前からあり、CI は Ubuntu なので見つからない（`os.getuid` を使う macOS 用の 4 件、`?` を含むフォルダ名を作る履歴の 5 件。Step 3 で判明） → 別のプランへ: [installable-workflows-followups](../installable-workflows-followups/rough/01-remaining-problems.md)
- [x] macOS と Linux のスケジューラーから `extra_path` が効くことを、実機で確かめていない（Step 3） → 別のプランへ: [installable-workflows-followups](../installable-workflows-followups/rough/01-remaining-problems.md)
- [x] `issue-to-pr` は、API キーが無いと、ISSUE にコメントせずに終了コード 2 で止まるようになった（Step 4） → 報告のみ（意図した変更）
- [x] Windows の既定の Git 設定では、`issue-to-pr` の差分の適用が必ず失敗していた。`claude-docker` を直した（Step 5） → 対応済み（Step 5）
- [x] `issue-to-pr` を macOS と Linux のスケジューラーから起動することは、試していない（Step 5） → 別のプランへ: [installable-workflows-followups](../installable-workflows-followups/rough/01-remaining-problems.md)
- [x] テスト用の `fdshg693/issue-to-pr-trial`（PR 2 件・ブランチ 2 本）と一時フォルダの片付けを、ユーザーに確かめる（Step 5） → ユーザーに確認する（了承なしに消さない）
- [x] `issue-to-pr` の改善の候補: PR の本文が `Closes #N` だけで、テストを実行していないことが分からない。push していない失敗でも、ISSUE のコメントに作業ブランチの名前が出る（Step 5） → 別のプランへ: [installable-workflows-followups](../installable-workflows-followups/rough/01-remaining-problems.md)
- [x] `timer.example.yaml` の `github-issue-poll` は clone の `.venv` の Python で起動する形のまま。インストールした `automation` で起動する例が無い（Step 5） → 別のプランへ: [installable-workflows-followups](../installable-workflows-followups/rough/01-remaining-problems.md)
- [x] スキルからリンクした `main` の README は、マージするまで古い（概要の「進め方」） → 別のプランへ: [installable-workflows-followups](../installable-workflows-followups/rough/01-remaining-problems.md)

## 完了記録

- **完了範囲**: `site-review`・`automation`・`claude-docker`・`issue-to-pr` を `skill-tools tools install` で入れ、どのリポジトリからでも使えるようにした。設定は clone の外に置け、`init` で見本から作れる。`issue-to-pr` は任意のリポジトリの ISSUE を処理できる。使い方のスキル `site-review-cli`・`automation-cli`・`issue-to-pr-cli` を足した。
- **検証結果**: 2026-12-28 に Windows で自動テストを流し、`site-review` 188 件、`claude-docker` 18 件（ほかに skip 3 件）、`issue-to-pr` 109 件が合格した。`automation` は 210 件が合格、61 件が skip、9 件が失敗（Step 3 の前からある Windows だけの失敗）。`issue-to-pr` は、別リポジトリの新しいセッションから、手動の 1 件と `automation timer run` からの 1 件が PR まで進んだ。macOS と Linux の実機では確かめていない。
- **計画との差分**: Step 5 の試行で `claude-docker` の改行の扱いに不具合が見つかり、直した。ほかは各ステップの「実行中に判明した変更」。
