---
type: Plan
status: implementing-in-progress
steps: # 上から実行順
  01-stop-agy-children: done
  02-shared-parts: done
  03-loop-budget: done
  04-loop-wait: in-progress
  99-wrap-up: todo
---

# 待つ・止める・聞き直す処理の共通化 実装プラン - 概要

経緯と検討した案は [rough/01-initial-idea.md](rough/01-initial-idea.md)。

## 要件

- `todo_runner` と `todo_detail_runner` で、実行全体の費用と時間に上限を付けられる（`--max-total-cost-usd`・`--max-total-minutes`）。
- 同じ 2 つで、選んだときだけ（`--wait`）、利用上限が解けるまで待ち、過負荷なら間隔を空けてやり直す。待っていることが画面と `runs list`・`runs show` で分かる。
- `auto_refactor` にある待ち方・上限の判定・JSON の受け取りを agentflow の共通層に移し、`auto_refactor` もそれを使う。`auto_refactor` のプロンプト・記録・止まり方は変えない。
- agy コアが、終わった後に子孫のプロセスを残さない。
- 新しい引数を付けない実行は、画面・終了コード・記録・プロンプトが今と同じ。

対象外:

- `todo_detail_runner` での `RESULT.json` の聞き直し。手元の記録には `todo_detail_runner` の反復が 3 回しかなく、必要かを判断できない。
- codex・cursor・copilot・cline・agy で、利用上限や過負荷を見分けること（`error_kind` を返すのは claude だけ）。
- 中断した実行の再開（`--resume`）、検証の失敗の扱い。
- `common/verify.py` と `automation` のプロセスの止め方。

## 実装ステップ

1. [01-stop-agy-children.md](01-stop-agy-children.md) — agy コアの不具合の修正。ほかのステップと独立
2. [02-shared-parts.md](02-shared-parts.md) — 3 つの部品を共通層に作り、`auto_refactor` を載せ替える
3. [03-loop-budget.md](03-loop-budget.md) — 反復ループに、実行全体の費用と時間の上限を足す
4. [04-loop-wait.md](04-loop-wait.md) — 反復ループに `--wait` を足す
5. [99-wrap-up.md](99-wrap-up.md) — 報告事項と完了記録

どのステップの後で止めても使える状態になる。

## 主要な決定事項

| 決定                                                                                        | 理由                                                                                                                                                                                         |
| ------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 部品は判定だけをし、sleep・画面・保存はしない。時刻と使った額は呼び出し側が渡す             | `auto_refactor` は同期で動き、使った額と時間を再開のために保存する。ループは非同期で、保存しない。判定だけなら両方で使える（ラフの「部品が額と時間を足す」から変更）                         |
| `--max-total-cost-usd` を使えるのは claude だけ。ほかのコアを使いうる設定では、起動時に断る | 次の 1 回で超えないと言うには、1 回の上限と実際の額の両方が要る。cursor には 1 回の上限が無く、cline は額が不明でも 0 と返すので区別できない（ラフの「額を返さないコアだけ断る」から広げた） |
| `--max-total-minutes` は全コアで使える                                                      | 額が分からないコアでも、全体に歯止めを付けられる                                                                                                                                             |
| `--wait` には `--max-total-minutes` を必須にする                                            | 利用上限が解けるのが数日後のこともある。待つ長さに必ず上限を付け、専用の引数は増やさない                                                                                                     |
| 既定では待たない                                                                            | 人が見ている実行では、すぐ止まるほうがよいことがある                                                                                                                                         |
| やり直しは同じ反復の中で、同じ呼び出しを使って行う。反復の数には入れない                    | `prepare` は `NEXT.md` を空にする。次の反復として始めると、引継ぎがプロンプトから消える                                                                                                      |
| 新しい終わり方は `max_cost` と `max_minutes`。終了コードは 1                                | `max_iterations` と同じ「途中で止めた」扱い。`auto_refactor` の `report.md` と同じ名前にする                                                                                                 |

## 変更/新規ファイル一覧

### 新規

- `agentflow/src/agentflow/common/{process,retry,budget,answer}.py` とそのテスト `test_*.py`

### 変更

- `agentflow/src/agentflow/cores/{agy,copilot_cli,claude}/core.py`、agy と claude のテスト
- `agentflow/src/agentflow/common/{interface,fake_core,loop,run_record}.py`、`test_loop.py`、`test_loop_endings.py`、`test_run_record.py`
- `agentflow/src/agentflow/core_views.py`、`test_core_views.py`
- `agentflow-workflows/src/agentflow_workflows/{command,runs}.py`、`test_command.py`、`test_runs.py`、`test_contract.py`
- `agentflow-workflows/src/agentflow_workflows/todo_runner/todo_runner.py`、`todo_detail_runner/{todo_detail_runner,test_todo_detail_runner}.py`
- `agentflow-workflows/src/agentflow_workflows/auto_refactor/{agents,settings,candidates,plan,cli}.py`、`tests/{test_loop_parts,test_combine}.py`
- 文書: 「ルール更新ポイント」のとおり

## ルール更新ポイント

- `agentflow/src/agentflow/common/AGENTS.md`（Step 1〜4）: 新しい 4 ファイル、`LoopHooks` に足す項目
- `agentflow/src/agentflow/cores/AGENTS.md`、`cores/agy/AGENTS.md`（Step 1・3）: プロセスの止め方、費用の上限を返すメソッド
- `agentflow/src/agentflow/common/docs/run-records.md`（Step 3・4）: 新しい `stop_reason`、`retries.jsonl`、`waiting`
- `agentflow/src/agentflow/common/docs/commit-and-verify.md`（Step 3・4）: 修正反復を足さない条件と、途中で上限に当たったときの終わり方
- `agentflow/src/agentflow/cores/claude/AGENTS.md`（Step 4）: 利用上限と過負荷で「`failed` として止まる」の説明
- `agentflow-workflows/src/agentflow_workflows/todo_runner/AGENTS.md`、`todo/AGENTS.md`（Step 3・4）: 中断の条件と、上限で止まったときの動き
- `agentflow-workflows/config.example.toml`（Step 4）: claude の上限のコメント
- `agentflow-workflows/docs/runs.md`（Step 4）: 待機中とやり直しの表示
- `agentflow-workflows/src/agentflow_workflows/auto_refactor/AGENTS.md`（Step 2）: `agents.py` の説明
- `_plugin/workflow-tools/skills/agentflow-cli/SKILL.md`（Step 3・4）: 上限の決め方、`--wait`、`stop_reason` の表。`meta.version` を上げる
- `agentflow-workflows/dogfood/backlog.md`（Step 3）: 「ワークフロー全体のコスト上限」を「済」へ移す

## 進め方

- **実行主体**: メインエージェントが `steps` の順に進める。Step 2〜4 は同じファイルを続けて直すので、分担しない。
- **テスト**: 作業単位ごとに、アンブレラのルートで次の 3 つを同時に流す。プラン作成時（2026-12-28）は、上の 2 つを合わせた 507 件が 45 秒、3 つ目の 224 件が 7 秒で、すべて成功。
  - `uv run pytest workflow/agentflow/src/agentflow/cores`
  - `uv run pytest workflow/agentflow/src/agentflow --ignore=workflow/agentflow/src/agentflow/cores`
  - `uv run pytest workflow/agentflow-workflows/src/agentflow_workflows --ignore=workflow/agentflow-workflows/src/agentflow_workflows/auto_refactor`
- **`auto_refactor` のテスト**（`uv run --directory workflow/agentflow-workflows pytest -n 4 --dist worksteal src/agentflow_workflows/auto_refactor`、2 分ほど）は、Step 2 の作業単位ごとと、Step 3・4 の終わりに 1 回ずつ流す。ほかのテストが終わってから、単独で流す。
- **クローンでの検査**: `auto_refactor/AGENTS.md` の規則により、`auto_refactor` のコードを変えるコミットの前に、変更を当てたクローンで全テスト・全解析・コミット時の検査を通す。Step 2 の最後、Step 3 の `settings.py`、Step 4 の `cli.py` の 3 回。課金は無い。`agentflow-workflows` のグループは、ほかと同時に流すと `test_campaign.py` の入った組が 1 組 600 秒の打ち切りに当たることがある（Step 2 で 1 回）。このファイルはテスト単位に分けて流す。打ち切られた組の残りのファイルも流し、合計が収集した件数と合うことを確かめる。Step 3 では `auto_refactor` の全テストをテスト単位で 9 組に分け、軽いグループ・解析と別々のクローンで同時に流し、打ち切り無しで 6 分弱だった。
- **版**: `agentflow-workflows` の版はコミット時のフックが上げる。スキルに書く「使える版」は、上がった後の番号を見て書く。
- `uv tool` で入れた `agentflow-workflows` は、このリポジトリのコードを直接読む。編集を始める前に、実行中のランナーと `auto_refactor` が無いことを確かめる。
