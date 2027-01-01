---
type: Plan Step
---

# 最後のステップ: 報告と削除の確認

手順は [plan-execution.md「完了後の後片付け」](../../../plans/guides/plan-execution.md#完了後の後片付け最後のステップ)。

## 報告事項

- [x] クラウドに届いた FB は未確認。AWS CLI でログインした端末で `skill-tools feedback list --cloud` を見る必要がある（プラン作成時） → 報告のみ
- [x] 手書きのプランを未コミットのまま `--plan` で渡すと、プラン自身も「ほかの人のもの。触らない」変更として指示文に載る（`open_record` の `preexisting` がプランを除いていない）。スキルには「コミットしてから渡す」と書いた。コードで除くかは未決（Step 3） → 報告のみ（直すかをユーザーに聞く）
- [x] 起動時に表示する形（`plan_file.SHAPE`）と `docs/workflows.md` に `status: ready` が無い。無くても動くが、承認の前に `revise` が 1 回余分に走る（Step 3） → 報告のみ（上と一緒に聞く）

## 完了記録

- **完了範囲**: 手書きのプランの引き取り（指示文・起動時の表示・承認の文）、`--max-steps` と `--note`、`agentflow-cli` スキル 1.4.2。FB 5 件は全て `fixed` で閉じ、`skill-tools feedback list` は空。
- **検証結果**: `agentflow` 767 件成功（2 件スキップ）、`agentflow-workflows` 658 件成功（`auto_refactor` の 245 件を含む）。実 API での起動は、課金されるので行っていない。
- **計画との差分**: スキルには、計画の 7 点に加えて、コミットしてから渡すこと、`status: ready`、「続きから:」のコマンドに付かない指定、追記と質問の期限の扱いを書いた（実装との照合で見つかった）。
