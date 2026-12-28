# workflow-tools

[`workflow/`](../../) 配下の CLI のうち、他のリポジトリから使うインストール型のものを、会話の中から判断付きで使うためのスキルを集めた Claude Code プラグイン。[`tools/_plugin/my-tools`](../../../tools/_plugin/my-tools/) と同じ形で、ツール本体は同梱しない。各スキルは、対応する CLI が別途インストール済みであることを前提にする。

## 収録スキル

| スキル                                             | 対象 CLI                                                                                                                             | インストール                                                                                                                       |
| -------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------- |
| [agentflow-cli](skills/agentflow-cli/SKILL.md)     | [`agentflow-workflows`](../../agentflow-workflows/AGENTS.md)（コーディングエージェントの反復ワークフロー）                           | `uv tool install --editable "workflow/agentflow-workflows[claude]"`（アンブレラのルートから）                                      |
| [automation-cli](skills/automation-cli/SKILL.md)   | [`automation`](../../automation/README.md)（コマンドの定期実行）                                                                     | `uv tool install --editable workflow/automation`（アンブレラのルートから）                                                         |
| [issue-to-pr-cli](skills/issue-to-pr-cli/SKILL.md) | [`issue-to-pr`](../../issue-to-pr/README.md)・[`claude-docker`](../../claude-docker/README.md)・`automation`（ISSUE から PR を作る） | `uv tool install --editable workflow/issue-to-pr` と `uv tool install --editable workflow/claude-docker`（アンブレラのルートから） |
| [site-review-cli](skills/site-review-cli/SKILL.md) | [`site-review`](../../site-review/README.md)（サイトの地図づくりと評価）                                                             | `uv tool install --editable workflow/site-review`（アンブレラのルートから）                                                        |

一覧は生成カタログ [skills/CATALOG.md](skills/CATALOG.md) も見る。各スキルの設計意図は同階層の `README.md`、実行時の手順は `SKILL.md`。

## 役割分担

- スキルは使い方と判断だけを扱い、インストールと設定の作成は行わない（[tool-companion-skills](../../../maintenance/docs/tool-companion-skills.md)）。
- オプション・設定キー・コアごとの準備の正本は `--help` と [`agentflow-workflows/AGENTS.md`](../../agentflow-workflows/AGENTS.md)・[`config.example.toml`](../../agentflow-workflows/config.example.toml) 、`automation` は [`automation/README.md`](../../automation/README.md)、`issue-to-pr` は [`issue-to-pr/README.md`](../../issue-to-pr/README.md)、`site-review` は [`site-review/README.md`](../../site-review/README.md) にあり、ここには重複させない。
- agentflow 自体を改善するサイクルは、このリポジトリ専用の [`agentflow-dogfood`](../../.claude/skills/agentflow-dogfood/SKILL.md) が扱う。
- `workflow/` の登録済み CLI が増えたら、別プラグインを作らずこのプラグインにスキルを足す。
