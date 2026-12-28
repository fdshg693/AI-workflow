---
type: Plan Step
---

# Step 2: site-review を登録し、スキルを書いて試す

## やること

`skill-tools tools install site-review` と `skill-tools skills install site-review-cli` で入るようにし、別リポジトリの新しいセッションで確かめる。続けて、置き場所のルールを新しい基準に直す。

スキルに書くのは次の 5 つ。オプションの説明は `--help` に任せる。

- 使うかどうか。決まった操作のテストには向かないこと
- 前提の確かめ方。足りなければ README を案内して止まる
- 課金されるもの（`run`）とされないもの（`map`）、Claude に画面が送られること
- 最初の 1 回（`map`）から `run`、`export`、直したあとの `--check` までの流れ
- 終了コードと、レポートの読み方

## 読むべきファイル・実行推奨Grep

**登録とスキルの形をそろえるため（優先度: 高）**

- 読む: `_plugin/workflow-tools/skills/agentflow-cli/{SKILL.md,README.md}` — 節の並びと `meta`
- 読む: `../maintenance/docs/tool-companion-skills.md`、`../maintenance/plugin/skills/changing-skills-and-tools/SKILL.md`
- 読む: `../registry/repo-tools.yaml` の冒頭と `agentflow-workflows`、`../registry/device-setup.yaml` の `workflow-agentflow-workflows` と `workflow-site-review*`

**同じことを書いている場所を漏らさないため（優先度: 高）**

- Grep: `agentflow-workflows. だけ|既定では.*repo-tools|stay unregistered` をアンブレラ全体で

**配る側の文書を直すため（優先度: 中）**

- 読む: `../docs/integrations/cli-tools.md` の `agentflow-workflows` の節、`../docs/integrations/justfile`
- 読む: `../maintenance/docs/device-setup.md` — `when` と `checks` に書けるもの

## 触るファイル

### 新規

- `_plugin/workflow-tools/skills/site-review-cli/{SKILL.md,README.md}`

### 変更

- `../registry/repo-tools.yaml` — `site-review` と、冒頭のコメント
- `../registry/device-setup.yaml` — `workflow-site-review` と `workflow-site-review-config`
- `../registry/ai-tools.yaml` — `workflow/_plugin` の説明文
- `../docs/integrations/{cli-tools.md,justfile}`
- `../maintenance/docs/repo-layout.md`
- `../maintenance/docs/tools-directory-layout.md`、`../maintenance/plugin/skills/committing/SKILL.md`、`../docs/integrations/claude-code.md`、`../README.md`（手書きの部分）、`../README_EN.md` — 登録済みは `agentflow-workflows` だけ、と読める所
- `README.md`、`site-review/README.md`、`playwright-app/README.md`、`_plugin/workflow-tools/{README.md,.claude-plugin/plugin.json}`

## 決定事項・注意点／落とし穴

| 決定                                                                                                 | 理由                                                                    |
| ---------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------- |
| `device-setup.yaml` の playwright-cli の項目は、条件を `command: site-review` に変える               | 今は「使うとき」という文だけなので、`skill-tools doctor` が判定できない |
| 設定の項目は「`run` を使うとき」という文の条件を残し、確かめる場所に `~/.config/site-review/` を足す | `map` だけの人に「不足」と出さない                                      |
| 合格の条件は「スキルと、そこからリンクした README だけで、導入から `map` の完了まで進む」            | スキル自身はインストールしない決まりなので、README まで含めて試す       |
| 合格するまで Step 3 に進まない                                                                       | 同じ形を 3 つに写すので、直すなら今がいちばん安い                       |

- `site-review/README.md` の「別のリポジトリで使う」は、`uv tool install --editable` を `skill-tools tools install site-review` に書き換える。
- `device-setup.yaml` の `id` は変えない。
- 登録すると、以後はフォルダの中のどの変更でも版が上がる（pre-commit）。
- 登録の検査は作業ツリーを読む。`workflow/` でコミットする前に、アンブレラの `registry/` を先に直しておく。
- スキルは公開サイトにも載る。手元のパスや、評価したサイトの名前を書かない。
- 試すセッションには、このプランも、このリポジトリの場所以外の手がかりも渡さない。README は手元の clone のものを読ませる（概要の「進め方」）。詰まった所は、答えを教えずに記録し、スキルか README を直して、新しいセッションで試し直す。

## ルール更新ポイント

- 概要の「ルール更新ポイント」の `repo-layout.md`・`README.md`・`repo-tools.yaml`。合格してから書く

## 作業単位

- [x] スキルと、`registry/`・`docs/integrations/` への登録
- [x] 別リポジトリの新しいセッションでの試行と、見つかった不足の修正
- [x] 置き場所のルールと、`playwright-app` の README の 1 行

## 実行中に判明した変更

- 試行は `claude -p`（sonnet）の新しいセッションで 2 回。どちらもスキルと README だけで、導入から `map` の完了まで進んだ。`run`（課金あり）と、公開した URL での確認は試していない。
- 1 回目で詰まった所をスキルと README に足した: 入口のパスでは範囲が絞られないこと、似たページは 3 つだけ開くこと、フォームの先の画面は開かず、地図にはボタンの名前だけが出ること、隠れたリンクの先も開くこと、画面の一覧を文章にするときは `run.json` を読むこと。後のスキルでも、「結果をエージェントがどのファイルで読むか」を書く。
- 試すときに `MSYS_NO_PATHCONV` を空でも設定すると、Git Bash の `playwright-cli` が落ちる。環境変数は要るものだけにする。
- `docs/integrations/cli-tools.md` には `site-review` を 10 番として足し、Cline プラグインを 11 番にした。

## 進め方

- **実行主体**: メインエージェント。試行だけ、会話を引き継がない別のセッションに任せる。
- 終わったら、試行で詰まった所と直した所をユーザーに報告し、Step 3 に進んでよいかを聞く。
