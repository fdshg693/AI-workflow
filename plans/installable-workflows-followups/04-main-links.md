---
type: Plan Step
---

# Step 4: スキルから `main` へのリンクを確かめる

## やること

スキル `site-review-cli`・`automation-cli`・`issue-to-pr-cli` からリンクした GitHub の `main` の文書が開け、参照先の節があることを確かめる。切れていれば直す。

着手の条件: ユーザーが `workflow` の作業ブランチを `main` へマージしていること。2026-12-28 の時点で、`windows` ブランチは `origin/main` より 16 コミット進んでいる。

## 調査観点

- 3 つの `SKILL.md` にある `github.com/fdshg693/AI-workflow/blob/main/…` の URL が開けるか — アンブレラで `just text-urls workflow/_plugin/workflow-tools/skills`
- `#` の後の節が、`origin/main` のその文書の見出しにあるか — `text-urls` は `#` の後を見ないので、別に確かめる。`git show origin/main:<path>` の見出しと照らす。見出しからアンカーを作る処理は、アンブレラの `tools/textgraph/textgraph/anchors.py` にある
- 作業ツリーのファイルでなく、必ず `git fetch` した `origin/main` と照らす。前に試したときは、手元のファイルに読み替えていた

## 調査結果

2026-12-29、`windows` のマージ（PR #23）を含む `origin/main`（`85029ed`）で確認した。切れたリンクは無く、`SKILL.md` は変えていない。

- 3 つのスキルから `main` への 15 件は、どれも URL が開け、`#` の後の節も `origin/main` の見出しにあった。
- 同じフォルダの `agentflow-cli` の 4 件（節の指定なし）も開けた。

## 作業単位

- [x] 確認し、切れていたら `SKILL.md` を直して `meta.version` を上げる（切れていなければ結果を書くだけ）

## 進め方

- **実行主体**: メインエージェント。マージがまだなら、このステップを `paused` にしてユーザーに知らせる。
