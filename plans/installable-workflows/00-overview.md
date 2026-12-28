---
type: Plan
status: implementing-in-progress
steps: # 上から実行順
  01-site-review-install: done
  02-site-review-skill: done
  03-automation: done
  04-issue-to-pr-install: done
  05-issue-to-pr-skill: in-progress
  99-wrap-up: todo
---

# ワークフローを別の環境に入れて使えるようにする 実装プラン - 概要

## 要件

- `site-review`・`automation`・`claude-docker`・`issue-to-pr` を、アンブレラの clone から `skill-tools tools install <名前>`（エディタブルインストール）で入れ、どのリポジトリからでもコマンドで使える。
- 設定は clone の外にも置ける。見本からの作成は `init` コマンドで済む。
- `issue-to-pr` は、このリポジトリ以外の ISSUE も処理できる。今は `workflow/` の checkout とその親しか対象にできない。
- 使い方はスキルから分かる。別リポジトリの新しいセッションが、スキルと、そこからリンクした README だけを頼りに、課金の無い 1 回を最後まで動かせる。
- 今の使い方（アンブレラのルートで `uv run`、clone の中の `config.toml`）は、設定を書き換えずにそのまま動く。

対象外:

- PyPI・GitHub Release・wheel での配布。アンブレラの clone があることを前提にする。`workflow/` だけの clone からのインストールも扱わない（`site-review` は workspace の `agentflow` を解決できない）。
- `auto_refactor` を他のリポジトリで使えるようにすること。このリポジトリ専用のまま。
- `playwright-app` のパッケージ化。別の環境で使う予定ができたら別のプランにする。ここでは README に「この場所で動かす実験」と書くだけ。
- `agentflow-workflows` の変更。すでに同じ形になっている。

## 実装ステップ

1. [01-site-review-install.md](01-site-review-install.md) — `site-review` の設定と記録を clone の外に置けるようにする
2. [02-site-review-skill.md](02-site-review-skill.md) — 登録し、スキルを書き、別リポジトリで試す。**結果をユーザーに見せ、この形で広げてよいかを聞いてから Step 3 に進む**
3. [03-automation.md](03-automation.md) — `automation` を同じ形にする
4. [04-issue-to-pr-install.md](04-issue-to-pr-install.md) — `claude-docker` と `issue-to-pr` を入れられるようにし、対象リポジトリを選べるようにする
5. [05-issue-to-pr-skill.md](05-issue-to-pr-skill.md) — 3 つの組み合わせをスキルにし、テスト用リポジトリで試す（課金あり）
6. [99-wrap-up.md](99-wrap-up.md) — 報告事項と完了記録

## 主要な決定事項

| 決定                                                                                                                                                       | 理由                                                                                                                                                |
| ---------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------- |
| 新しい配布の仕組みは作らず、`repo-tools.yaml`・`skill-tools`・`workflow-tools` プラグインを使う                                                            | `agentflow-workflows` がこの形で動いている                                                                                                          |
| 設定を探す順は `--config` → 環境変数 → `~/.config/<名前>/` → clone の中。`site-review` だけは、環境変数の次に `<作業先の Git ルート>/.site-review/` も見る | `agentflow-workflows` に合わせ、`XDG_CONFIG_HOME` にも従う。最後に clone の中を見るので、今の設定が動き続ける                                       |
| `claude-docker` と `issue-to-pr` は、作業先の設定と `.env` を読まない                                                                                      | 作業先は、他人も書ける対象リポジトリでありうる。コミットされた `.env` の `GIT_SSH_COMMAND` などで任意のコマンドが動き、費用の上限も変えられてしまう |
| 使った設定ファイルの場所を、起動時に標準エラーへ 1 行出す                                                                                                  | 候補が増えると、どれが効いたか分からなくなる。作業先の設定で費用の上限が変わることにも気づける                                                      |
| 場所を探すコードは `claude-docker`（`issue-to-pr` も使う）と `site-review` に別々に持つ。`agentflow` からは切り出さない                                    | 短い処理で、`claude-docker` は `agentflow` に依存していない。`agentflow` は [plan-runner](../plan-runner/00-overview.md) が変更中                   |
| `automation` だけは設定を自動で探さず、今のとおりパスを必ず渡す                                                                                            | `timer sync` は YAML に無い登録を消す。違う YAML を拾うと、動いているジョブが消える                                                                 |
| `init` は見本を写すだけ。既にあれば上書きせずに止まる。秘密は書かない。clone の中に設定があれば、以後は写したほうが優先されると知らせる                    | 手で直した設定を壊さず、黙って見本の値に切り替わるのも防ぐ                                                                                          |
| スキルは目的ごとに 1 つ（サイトを評価する・定期実行する・ISSUE から PR を作る）                                                                            | パッケージごとに分けると、組み合わせ方がどこにも書かれない                                                                                          |
| スキルはインストールも設定の作成もしない。足りなければ README の手順を案内して止まる                                                                       | 今の決まり（`maintenance/docs/tool-companion-skills.md`）。導入の入口は `skill-tools-cli` スキルと各 README が持つ                                  |
| アンブレラ側の変更（`registry/`・`maintenance/docs/`・`docs/integrations/`）は、各ステップのポインタ更新のコミットに入れる                                 | 登録とコマンドの変更が揃わないと検査に通らない。量が少なく、別のプランに分けるほどではない                                                          |

## 変更/新規ファイル一覧

パスは `workflow/` から。`../` はアンブレラ。

### 新規

- `site-review/site_review/paths.py`、`site-review/tests/{test_paths,test_run_command}.py`
- `automation/automation/setup.py`、`automation/tests/test_setup.py`
- `claude-docker/claude_docker/paths.py`、`claude-docker/tests/test_paths.py`、`claude-docker/tests/test_cli.py`
- `_plugin/workflow-tools/skills/{site-review-cli,automation-cli,issue-to-pr-cli}/{SKILL.md,README.md}`

### 変更

- `site-review/`・`automation/`・`claude-docker/`・`issue-to-pr/` のコード・見本・テスト・`README.md`・`AGENTS.md`（内訳は各ステップ）
- `README.md`、`docs/coding-conventions.md`、`playwright-app/README.md`、`_plugin/workflow-tools/{README.md,.claude-plugin/plugin.json}`
- `../registry/{repo-tools,device-setup,ai-tools}.yaml`
- `../maintenance/docs/{repo-layout,tools-directory-layout,uv-workspace}.md`、`../maintenance/scripts/check/run_workspace_tests.py`、`../maintenance/plugin/skills/committing/SKILL.md`
- `../docs/integrations/{cli-tools.md,claude-code.md,justfile}`、`../README.md`、`../README_EN.md`

## ルール更新ポイント

- `../maintenance/docs/repo-layout.md` の「置き場所の判定基準」（Step 2）: 「既定では登録せず、スキルも持たない」を、「別の環境で使うものは、登録・clone の外に置ける設定・スキルの 3 つを揃える。揃わないものは、この場所で動かすものとして README に書く」に変える。同じことを書いている `README.md` と `../registry/repo-tools.yaml` の冒頭のコメントも直す
- `docs/coding-conventions.md` の 1（Step 1・2）: 設定の置き場所の決まりに、探す順と `init` を足す
- 各パッケージの `AGENTS.md`: 設定を探す順と、記録の置き場所

## 進め方

- **実行主体**: メインエージェントが `steps` の順に進める。同じ形を前のステップから写すので、並行させない。
- 試すときは、`UV_TOOL_DIR`・`UV_TOOL_BIN_DIR`・`XDG_CONFIG_HOME`・`SITE_REVIEW_DATA` を一時フォルダに向ける。端末のツール、本物の設定、記録に触らない。特に `~/.config/` に見本を残すと、clone の中の今の設定より優先される。
- 別のセッションに試させるときは、スキルにある GitHub の `main` の URL を、手元の clone の同じファイルに読み替えるよう最初に伝える。`main` は push とマージまで古いままで、そのどちらにもユーザーの了承が要るため。公開した URL で読めることは、マージのあとに確かめる。
- [plan-runner](../plan-runner/00-overview.md) の残りのステップも `README.md` と `playwright-app` に触る。同じファイルを変えるステップは同時に進めず、先に終わったほうをコミットしてから始める。
- `../registry/` などから作られる生成物（`../.claude-plugin/`、`../docs/integrations/device-setup.md`、`skills/CATALOG.md`、ルートの `repo-tools.yaml`）は、コミットのフックが直す。手で直さない。
