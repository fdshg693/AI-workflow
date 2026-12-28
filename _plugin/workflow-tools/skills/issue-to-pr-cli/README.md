# issue-to-pr-cli スキルについて

[`workflow/issue-to-pr/`](../../../../issue-to-pr/README.md)・[`workflow/claude-docker/`](../../../../claude-docker/README.md)・[`workflow/automation/`](../../../../automation/README.md) を組み合わせて ISSUE から PR を作る流れを、Claude が任意のリポジトリの会話の中から使えるようにするためのスキル。このファイルは人間のメンテナ向けで、Claude が実行時に読むのは [SKILL.md](SKILL.md)。

## なぜこのスキルがあるか

- 利用者の目的は 1 つなのに、設定は 3 つのパッケージに分かれている。どこで足りないかが分かりにくいので、順に確かめさせる。パッケージごとのスキルに分けない。
- 課金に加え、push・PR・ISSUE へのコメントが外に見える。失敗してもコメントが付く。`issue-to-pr` に `--dry-run` は無い。
- `automation issue poll` は番号を選べないので、起動の前に下見（`poll --dry-run`）を挟ませる。下見は、了承の材料であって了承の代わりではない。
- ISSUE の本文がそのままエージェントへの指示になる。手動の `issue-to-pr` には認可が無く、`automation issue` が見るのもラベルを付けた人だけ。
- `automation issue poll` は、起動した処理が失敗しても終了コード 0 で終わる。

## 範囲

手動の 1 件 → ラベルからの 1 回 → 定期実行の順に並べ、前の段まででも役に立つようにする。常時の監視へ急がせない。定期実行の登録は [automation-cli](../automation-cli/SKILL.md) に任せ、ここには ISSUE の監視に特有の点だけを書く。`claude-docker` の単体実行は扱わない。

## 情報源と保守

- 仕様の正本は `--help`・見本の設定のコメント・各パッケージの README と AGENTS.md。設定項目の一覧を SKILL.md に複製しない。
- 配布先には `workflow/` のソースが無いので、SKILL.md からは GitHub の URL で参照する。README の見出しを変えたら、SKILL.md のアンカーも直す。
- 次を変えたら、SKILL.md を直して `meta.version` を上げる: 終了コードと JSON の項目、設定と API キーを探す場所、認可の方法、コンテナで使えるツール、見本の費用の上限とタイムアウト、下見（`poll --dry-run`）の動きと出力。
- `issue-to-pr` は `claude-docker` をライブラリとして使うが、`registry/repo-tools.yaml` の `requires_tools` には書けない（uv workspace の外の依存は `library` の検査に落ちる）。代わりに `meta.requires_repo_tools` に 3 つとも書く。
- `meta.requires_install` は、アンブレラの `registry/repo-tools.yaml` の `install` と同じ文字列にする。
- 起動の前に了承を得る手順と、公開リポジトリの注意は外さない。
- インストールと設定の作成は扱わない（[tool-companion-skills](../../../../../maintenance/docs/tool-companion-skills.md)）。
