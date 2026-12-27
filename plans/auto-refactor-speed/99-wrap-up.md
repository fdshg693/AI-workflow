---
type: Plan Step
---

# 最後のステップ

手順は[完了後の後片付け](../../../plans/guides/plan-execution.md#完了後の後片付け最後のステップ)に従う。依頼元（`58ca2e5c-9de2-4d49-8029-1310ab15e3ee`）には、段階ごとの前後の所要時間、厳しさの確認結果、コミット、残ったことを `done` で返す。

## 報告事項

- [ ] `tools/skill-tools` の `test_unusable_archive_falls_back_once_with_one_warning` は、gzip の作成時刻がテスト名に入り、流すたびに名前が変わる。このパッケージを対象にすると、毎回 1 分ほどの流し直しが起きる。固定の `ids` を付ければ消える（`tools` リポジトリの変更なので、このプランには入れない）（計測）
- [ ] `maintenance/scripts` のテストは `tools/textgraph` と、登録済みの全ツールの版・起動コマンドを読むが、`scope.toml` の `used_by` に無い。足すとゲートが早く気づく代わりに、サイクルが延びる（計画時の調査）
- [ ] `agent-compat/hooks/agent-hook-kit` のテストは、自動リファクタのどのグループにも入っていない。変えてもゲートは「テストの対応が分からない」で不合格にするが、節目では流れない（計測）

## 完了記録
