---
type: Plan Step
---

# 最後のステップ: 報告と削除の確認

手順は [plan-execution.md「完了後の後片付け」](../../../plans/guides/plan-execution.md#完了後の後片付け最後のステップ)。

## 報告事項

- [ ] `agent_failed` で止まると、`prepare` が空にした `NEXT.md` の引継ぎは、次の起動に渡らない（今からある動き。中身は記録の `before/` に残る）
- [ ] Windows では、agy と copilot_cli のコアが孫プロセスを止めない（今からある動き）
- [ ] copilot_cli のコアは、正常終了のときにグループへ SIGKILL を送らないので、孫プロセスが残りうる（今からある動き。Step 1 の見直しでコードから分かった。再現は試していない）
- [ ] 本物の利用上限での `--wait` は未確認。次に起きたときに `runs show` で確かめる
- [ ] `RESULT.json` の聞き直しが要るかは、`todo_detail_runner` の記録が増えてから数える
- [ ] `common/loop.py` が 500 行を超え、解析の `large-file` の指摘が 1 件増えた（Step 3 で 560 行。増えた分の多くは `LoopOptions` の説明）。Step 4 でさらに増えるので、終わったら `LoopOptions`・`LoopHooks` を別ファイルに分けるかを決める

## 完了記録
