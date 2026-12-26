# findings の書式

`agentflow-workflows/dogfood/findings/<run_id>.md` に置く。値は `runs show <run_id>`（`python -m agentflow_workflows.runs show <run_id> --log-dir <W>/agentflow-workflows/logs`）から写す。

```markdown
# <run_id>

| 項目     | 値                                                         |
| -------- | ---------------------------------------------------------- |
| ブランチ | dogfood/<slug>                                             |
| ネタ     | backlog.md の見出し（またはその要約）                      |
| 目標     | --goal にそのまま渡した文                                  |
| モデル   | sonnet（実 ID: claude-sonnet-5-6 など。runs show の値）    |
| SSOT     | registry/models.yaml の reviewed_at（例: 2026-12-17）      |
| 反復     | <数> / 上限 <max_iterations>（stop_reason: <stop_reason>） |
| コスト   | $<合計>                                                    |
| 検証     | <preset>、pass/fail の回                                   |
| 結果     | 取り込み（<コミット>）/ 捨てた / 一部取り込み              |

## 成果物の評価

目標をどこまで満たしたか。差分の良し悪し（余計な変更・テストの有無・規約違反）を 3〜5 行。

## findings

### <分類>: <一言>

- 何が起きたか: 根拠の反復（`--iteration N`）、コミット、セッションのイベント
- 原因: 切り分けた結果（推測なら推測と書く）
- 改善案: どこを直すか（ファイル・プロンプト・backlog）

（findings ごとに繰り返す。分類は SKILL.md の表の 5 つ）

## backlog への反映

- 足したネタ: <見出し>
- 済にしたネタ: <見出し>
```
