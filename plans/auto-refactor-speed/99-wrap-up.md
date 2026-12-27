---
type: Plan Step
---

# 最後のステップ

手順は[完了後の後片付け](../../../plans/guides/plan-execution.md#完了後の後片付け最後のステップ)に従う。依頼元（`58ca2e5c-9de2-4d49-8029-1310ab15e3ee`）には、段階ごとの前後の所要時間、厳しさの確認結果、コミット、残ったことを `done` で返す。

## 報告事項

- [x] `tools/skill-tools` の `test_unusable_archive_falls_back_once_with_one_warning` は、gzip の作成時刻がテスト名に入り、流すたびに名前が変わる。このパッケージを対象にすると、毎回 1 分ほどの流し直しが起きる。固定の `ids` を付ければ消える（`tools` リポジトリの変更なので、このプランには入れない）（計測） → `tools` の `plans/skill-tools-found-bugs.md` の `stable-test-names`
- [x] `maintenance/scripts` のテストは `tools/textgraph` と、登録済みの全ツールの版・起動コマンドを読むが、`scope.toml` の `used_by` に無い。足すとゲートが早く気づく代わりに、サイクルが延びる（計画時の調査） → [残っている問題](../auto-refactor-followups/rough/01-remaining-problems.md)の「節目と `combine`」
- [x] `agent-compat/hooks/agent-hook-kit` のテストは、自動リファクタのどのグループにも入っていない。変えてもゲートは「テストの対応が分からない」で不合格にするが、節目では流れない（計測） → [残っている問題](../auto-refactor-followups/rough/01-remaining-problems.md)の「節目と `combine`」
- [x] 後から測る変更前で、最初から skip になるテストは、環境の故障でも確かめない（`importorskip` など）。変更前も変更後も skip なら比較から外れるので、節目では見つからない。ふだんから skip は多く、毎回新しいクローンを作ることになるため入れていない。`main` への PR の CI では流れる（Step 1） → [残っている問題](../auto-refactor-followups/rough/01-remaining-problems.md)の「節目と `combine`」
- [x] `tools/skill-tools` の名前が変わるテスト（上の 1 件目）は、節目でも毎回、2 回目の測定と新しいクローンでの確かめを起こす。変更が何であっても起きるので、直す効果は「このパッケージを対象にしたとき」だけではない（Step 2） → `tools` の `plans/skill-tools-found-bugs.md` の `stable-test-names`
- [x] `workflow/agentflow-workflows` を節目で流すと（`maintenance/`・`workflow/` が変わったときだけ）、ほかの処理が動いている端末では、`test_campaign.py` を含む分割が 600 秒の打ち切りに当たる。変更前が打ち切られると比較から外れ、`report.md` の「節目で比べていないもの」に出るだけで合格になる。分割を増やすか、pytest-xdist を使うかを決める（Step 3） → [残っている問題](../auto-refactor-followups/rough/01-remaining-problems.md)の「節目と `combine`」
- [x] `combine` で複数の採用が同時に落ちると、外した理由に、ほかの採用が原因の失敗まで載る（`checkpoint.py` の `_remove` が、その時の失敗を全部書く）。外す判定は正しいが、理由だけを読むと原因を取り違える（Step 5） → [残っている問題](../auto-refactor-followups/rough/01-remaining-problems.md)の「節目と `combine`」

## 完了記録

- **完了範囲**: 開始前の測定を対象と利用者に絞り、自動リファクタ自身のテストを節目から外せるようにし、run の終わりの全テストを取り込みの前の `combine` に移した。結果をクローンの外で使い回し、プランの警告と報告の見出しも直した。
- **検証結果**: 小さな run 2 本を取り込める状態にするまでの、サイクル以外の時間は 2962 秒から 523 秒。ゲートの結果は見本 32 件で変更前と一致し、`combine` は壊す変更 4 件だけを外した（[Step 5](05-measure.md)）。
- **計画との差分**: 見込みの約 450 秒より約 70 秒長い。課金を伴う run は流していない。
- **コミット**: `workflow` の `4a4876d`・`989bf5a`・`bc78ff9`・`d064894`・`fb897e5`・`dc87649`・`ae066f7`。
