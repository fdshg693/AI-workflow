@./README.md

## このフォルダだけを開いたとき

アンブレラ（fdshg693/AI）の `workflow/` として clone されている前提。共通の手順（Junction・フックの作り方、`_umbrella/` の扱い、2 段階コミット）は [repo-layout](../maintenance/docs/repo-layout.md#サブモジュールを単体で開く)。

- `uv run`・pnpm はアンブレラの workspace を使う。このフォルダ直下に `pyproject.toml`・`package.json`・`pnpm-workspace.yaml` を置かない。単体 clone ではワークフローごとに `uv run --project <name>` で動かす。
- このリポジトリが変更の中心になるプランは `plans/` に書き、[plans/AGENTS.md](plans/AGENTS.md) の運用に従う。
- `.env`・秘密鍵などのローカル設定はワークフローごとのディレクトリに置く（gitignore 済み）。足したら、アンブレラの `registry/local-configs.yaml` と `registry/device-setup.yaml`（端末に必要な設定の一覧）にも書く。
