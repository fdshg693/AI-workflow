# site-review-cli スキルについて

[`workflow/site-review/`](../../../../site-review/README.md) の `site-review` CLI を、Claude が任意のリポジトリの会話の中から使えるようにするためのスキル。このファイルは人間のメンテナ向けで、Claude が実行時に読むのは [SKILL.md](SKILL.md)。

## なぜこのスキルがあるか

- `map` は無料、`run` は課金され、画面が Claude に送られる。この違いは、起動する前に知らないと困る。
- `run` → `export` → 直す → `--check` の流れと、「挙がらなかった」と「直った」の違いは、`--help` からは分からない。
- 上限で止まっても終了コードは 0 なので、終了コードだけでは途中で終わったことに気付けない。

## 情報源と保守

- 仕様の正本は `--help` と [`site-review/README.md`](../../../../site-review/README.md)。オプションの表・設定のキー・記録の場所の探し方は SKILL.md に複製しない。
- 配布先には `site-review/` のソースが無いので、SKILL.md からは GitHub の URL で参照する。相対リンクにしない。README の見出しを変えたら、SKILL.md のアンカーも直す。
- 終了コードか、課金されるコマンドを変えたら、SKILL.md の表を直して `meta.version` を上げる。
- `meta.requires_install` は、アンブレラの `registry/repo-tools.yaml` の `install` と同じ文字列にする。
- 公開サイトにも載る。手元のパスや、評価したサイトの名前を書かない。
- インストールと設定の作成は扱わない（[tool-companion-skills](../../../../../maintenance/docs/tool-companion-skills.md)）。
