---
type: Plan Step
---

# Step 5: ISSUE から PR を作る組み合わせをスキルにする

## やること

`claude-docker` と `issue-to-pr` を登録し、スキル `issue-to-pr-cli` を書く。テスト用のリポジトリで、手動の 1 件と、`automation issue poll` からの 1 件を通す。

スキルは次の順に並べる。前の段まででも役に立つようにし、常時の監視へ急がせない。

1. 手動で ISSUE を 1 件処理する（`claude-docker`・`issue-to-pr`）
2. ラベルを付けた ISSUE を `automation issue poll` で 1 回だけ処理する
3. 定期実行に載せる（登録は `automation-cli` スキルに任せる）

## 読むべきファイル・実行推奨Grep

**手順と安全の条件を正しく書くため（優先度: 高）**

- 読む: `issue-to-pr/README.md`、`automation/README.md` の「ISSUE トリガー」、`claude-docker/README.md` の「実行境界」
- 読む: `automation/AGENTS.md` の「ISSUE トリガーのタイムアウトの関係」 — 3 つの上限の大小

**形をそろえるため（優先度: 中）**

- 読む: Step 2・3 で書いたスキル

## 触るファイル

### 新規

- `_plugin/workflow-tools/skills/issue-to-pr-cli/{SKILL.md,README.md}`

### 変更

- `issue-to-pr/README.md` — 導入から 1 件目までを、別リポジトリの目線で並べ直す
- `README.md` — 「中身」に、別の環境で使えるものと、その入口のスキルの表を置く
- `_plugin/workflow-tools/{README.md,.claude-plugin/plugin.json}`
- `../registry/{repo-tools,device-setup,ai-tools}.yaml`、`../docs/integrations/{cli-tools.md,justfile}`

## 決定事項・注意点／落とし穴

| 決定                                                                               | 理由                                                                              |
| ---------------------------------------------------------------------------------- | --------------------------------------------------------------------------------- |
| スキルは 1 つにし、3 つのパッケージの設定を順に確かめさせる                        | 利用者の目的は 1 つ。どこで足りないかが分からないことが、今いちばんの詰まりどころ |
| 起動の前に、対象リポジトリ・ISSUE 番号・1 件の費用の上限を見せて了承を得る         | 課金に加え、push・PR・ISSUE へのコメントが外に見える                              |
| 公開リポジトリでは、ISSUE の本文が外部の入力であることと、認可の仕組みを必ず伝える | 本文がそのままエージェントへの指示になる                                          |

- 試すには、ユーザーが用意するテスト用の GitHub リポジトリと、費用（1 件の上限は見本で $5、2 件）が要る。始める前に了承を得る。用意できなければ、このステップを `paused` にする。
- 合格の条件: 別リポジトリの新しいセッションが、スキルとリンク先の README だけで、2 件とも PR の確認まで進む。
- 手動の `poll` は普段の PATH で動くので、定期実行だけで起きる失敗は見つからない。2 件目は `automation timer run` を通し、macOS と Linux では PATH を登録と同じ値に絞って起動する。
- `requires_tools` に `claude-docker` は書かない。workspace の外の依存は `library` として認められず、検査に落ちる。スキルの `requires_repo_tools` に 3 つとも書いて補う。
- テスト用リポジトリに作った PR・ブランチの片付けは、ユーザーに確かめてから行う。

## ルール更新ポイント

- なし（ルールは Step 2 で直す）。試行で決まりが変わったら、そのルールを直す

## 作業単位

- [x] 登録・スキル・README
- [x] テスト用リポジトリでの 2 件の試行と修正
- [x] `workflow/README.md` の入口の表

## 実行中に判明した変更

- 試行は、非公開の `fdshg693/issue-to-pr-trial` で、`claude -p`（sonnet）の新しいセッションに任せた。1 回目は ISSUE #1 で `git apply failed` になり、直したあとの 2 回目で、手動の 1 件と `automation timer run` からの 1 件がどちらも PR まで進んだ。費用は 1 件 $0.03 以下。
- 失敗の原因は `claude-docker`。`core.autocrlf=true`（Git for Windows の既定）では `git archive` が CRLF で書き出し、返った差分がコミットに当たらない。改行を変えずに書き出すように直し、テストを足した。
- 失敗した試行の worktree はファイルを展開しておらず、中は空。「調査用に残す」と読める README を直した。
- 試行は Windows だけで行った。macOS と Linux で PATH を絞った起動は試していない。

## 進め方

- **実行主体**: メインエージェント。試行は別のセッションに任せ、課金と外への書き込みの了承は、始める前にメインエージェントがユーザーから得る。
