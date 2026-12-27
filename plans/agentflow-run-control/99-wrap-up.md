---
type: Plan Step
---

# 最後のステップ: 報告と削除の確認

手順は [plan-execution.md「完了後の後片付け」](../../../plans/guides/plan-execution.md#完了後の後片付け最後のステップ)。

## 報告事項

- [ ] `agent_failed` で止まると（`--wait` のやり直しを見送って `max_cost`・`max_minutes` で止まったときも）、`prepare` が空にした `NEXT.md` の引継ぎは、次の起動に渡らない（今からある動き。中身は記録の `before/` に残る）
- [ ] Windows では、agy と copilot_cli のコアが孫プロセスを止めない（今からある動き）
- [ ] copilot_cli のコアは、正常終了のときにグループへ SIGKILL を送らないので、孫プロセスが残りうる（今からある動き。Step 1 の見直しでコードから分かった。再現は試していない）
- [ ] 本物の利用上限での `--wait` は未確認。次に起きたときに `runs show` で確かめる
- [ ] `RESULT.json` の聞き直しが要るかは、`todo_detail_runner` の記録が増えてから数える
- [ ] `common/loop.py` が 500 行を超え、解析の `large-file` の指摘が 1 件増えた（Step 3 で 560 行。増えた分の多くは `LoopOptions` の説明）。Step 4 で 648 行になった。`LoopOptions`・`LoopHooks` を別ファイルに分けるかを決める
- [ ] `agentflow-workflows` の `command.py` も 500 行を超え、`large-file` の指摘が 1 件増えた（Step 4 の引数の説明など）。反復用の引数（`add_loop_args`・上限の検査）を別ファイルに分けるかを決める

## 完了記録
