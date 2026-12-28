# automation-cli スキルについて

[`workflow/automation/`](../../../../automation/README.md) の `automation` CLI を、Claude が任意のリポジトリの会話の中から使えるようにするためのスキル。このファイルは人間のメンテナ向けで、Claude が実行時に読むのは [SKILL.md](SKILL.md)。

## なぜこのスキルがあるか

- `timer sync` は端末全体に効き、YAML に無い登録を消す。リポジトリごとに YAML を作ると互いに消し合う。`--help` を読むだけでは気付きにくい。
- 手動では動き、スケジューラーからは PATH の違いで失敗することが多い。
- 無効なジョブや名前の間違いは終了コード 0、`sync` の一部の失敗も 0 で終わる。終了コードだけでは気付けない。

## 範囲

時刻トリガーを中心に扱う。ISSUE トリガーは「何ができるか」までにする。

## 情報源と保守

- 仕様の正本は `--help`・見本の YAML のコメント・[`automation/AGENTS.md`](../../../../automation/AGENTS.md)。項目の一覧を SKILL.md に複製しない。
- 配布先には `automation/` のソースが無いので、SKILL.md からは GitHub の URL で参照する。README の見出しを変えたら、SKILL.md のアンカーも直す。
- 終了コード、`sync` が登録を消す条件、`--dry-run` の出力を変えたら、SKILL.md を直して `meta.version` を上げる。
- `meta.requires_install` は、アンブレラの `registry/repo-tools.yaml` の `install` と同じ文字列にする。
- `sync` の前に `--dry-run` を見せて了承を得る手順は外さない。
- インストールと設定の作成は扱わない（[tool-companion-skills](../../../../../maintenance/docs/tool-companion-skills.md)）。
