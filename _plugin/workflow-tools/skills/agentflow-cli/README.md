# agentflow-cli スキルについて

[`workflow/agentflow-workflows/`](../../../../agentflow-workflows/AGENTS.md) の `agentflow-workflows` CLI を、Claude が任意のリポジトリの会話の中から使えるようにするためのスキル。このファイルは人間のメンテナ向けで、Claude が実行時に読むのは [SKILL.md](SKILL.md)。

## なぜこのスキルがあるか

- オプションは `--help` で分かるが、「そもそも使うか」「どのワークフローか」「起動前に何をユーザーと決めるか」「止まった理由をどう読むか」は `--help` に書けない。スキルはこの判断だけを持つ。
- 課金とファイルの書き換えを伴い、`--verify` はエージェントが書いたコードをユーザーの権限で実行する。知らずに付けると危ない。
- 全タスクが `done` の `todo.json` が残っていると、新しい目標を渡しても何もせず成功で終わる。終了コードだけでは気付けない。

## `agentflow-dogfood` との違い

| スキル                                                                       | 目的                                           | 配布                       |
| ---------------------------------------------------------------------------- | ---------------------------------------------- | -------------------------- |
| `agentflow-cli`                                                              | 任意のリポジトリで agentflow を使う            | マーケットプレイスに載せる |
| [`agentflow-dogfood`](../../../../.claude/skills/agentflow-dogfood/SKILL.md) | agentflow に自分のコードを直させ、欠点を集める | このリポジトリ専用         |

`workflow/` を開いたセッションでは両方が見えうる。取り違えないよう、`agentflow-cli` の description に「agentflow 自体の改善は対象外」と書いている。description を直すときもこの一文を残す。

## 情報源と保守

- 仕様の正本は `--help`・[`agentflow-workflows/AGENTS.md`](../../../../agentflow-workflows/AGENTS.md)・[`config.example.toml`](../../../../agentflow-workflows/config.example.toml)。オプション表・設定キー・コアごとの準備を SKILL.md に複製しない。
- コア・モデルの目安は、`model-comparison.md` と `registry/models.yaml` を案内するだけにする。モデル ID・実測値・コアごとの上限の値を SKILL.md に書かない。
- 新しい版でだけ出る表示（USED 列など）を SKILL.md に書くときは、その版を添える。配布先の agentflow は古いことがある。
- 配布先には `agentflow-workflows/` のソースが無いので、SKILL.md からは GitHub の URL で参照する。相対リンクにしない。
- ワークフローを足したら「ワークフローを選ぶ」の表と description、`stop_reason` を変えたら「結果を読む」の表を直し、`meta.version` を上げる。`stop_reason` の定義は `agentflow/src/agentflow/common/run_record.py` の `StopReason`。
- `meta.requires_install` は、アンブレラの `registry/repo-tools.yaml` の `install` と同じ文字列にする。
- 利用者の FB から足した具体例（モデルごとの反復数の例・Biome での外し方と `--error-on-warnings`）は、実物で確かめた版を書く。Biome は 2.6.11 で確かめた。`todo.json` などの state ファイルの置き場所は変えない方針（多くのコアが作業フォルダの外へ書けないため）なので、lint の回避策は利用者側で外す書き方のままにする
- `--ask` の節に書くのは、起動者のエージェントの判断（付けるとき・誰が答えるか・何を報告するか）と、待ち方の流れだけ。質問の形・引数・`wait` の結果の一覧は [`asks.md`](../../../../agentflow-workflows/docs/asks.md) が正本
- インストールと設定の作成は扱わない（[tool-companion-skills](../../../../../maintenance/docs/tool-companion-skills.md)）。
