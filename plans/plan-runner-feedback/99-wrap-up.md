---
type: Plan Step
---

# 最後のステップ: 報告と削除の確認

手順は [plan-execution.md「完了後の後片付け」](../../../plans/guides/plan-execution.md#完了後の後片付け最後のステップ)。

## 報告事項

- [ ] クラウドに届いた FB は未確認。AWS CLI でログインした端末で `skill-tools feedback list --cloud` を見る必要がある（プラン作成時）
- [ ] 手書きのプランを未コミットのまま `--plan` で渡すと、プラン自身も「ほかの人のもの。触らない」変更として指示文に載る（`open_record` の `preexisting` がプランを除いていない）。スキルには「コミットしてから渡す」と書いた。コードで除くかは未決（Step 3）
- [ ] 起動時に表示する形（`plan_file.SHAPE`）と `docs/workflows.md` に `status: ready` が無い。無くても動くが、承認の前に `revise` が 1 回余分に走る（Step 3）

## 完了記録
