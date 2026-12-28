---
type: Plan Step
---

# Step 2: PR の本文と ISSUE のコメントを事実に合わせる

## やること

- PR の本文に、自動で作ったこと、テストを実行していないこと、マージの前に人が確かめることを書く。`Closes #N` は残す。
- ISSUE のコメントの「作業ブランチ」の行を、そのブランチが GitHub にあると確かめられたときだけ出す。
- Git の時間切れを短いエラーにする。今は、手元のパスとブランチ名を含むコマンド全体が、ISSUE の「エラー内容」に載る。

## 読むべきファイル・実行推奨Grep

**今の条件を確かめるため（優先度: 高）**

- 読む: `issue-to-pr/issue_to_pr/pipeline.py` の `run` — push の前後の流れ、既存の PR の再利用、中断した試行の再開
- 読む: `issue-to-pr/issue_to_pr/report.py` — 今は worktree を作ったかどうかでブランチの行を決めている
- 読む: `issue-to-pr/issue_to_pr/git_target.py` の `run_git`・`recover`・`push`・`remote_head` — `run_git` は時間切れの例外を捕まえていない

**書き方をそろえるため（優先度: 中）**

- 読む: `issue-to-pr/issue_to_pr/github.py` の `create_issue_comment` — 複数行の本文を標準入力で渡す既存の形
- 読む: `issue-to-pr/tests/test_pipeline.py`・`test_report.py`・`test_github.py` — `create_pr` の呼び出しは `test_pipeline.py` が見ているが、`gh` に渡す引数と本文のテストは無い
- Grep: `作業ブランチの名前` — スキルの注意書き

## 触るファイル

### 変更

- `issue-to-pr/issue_to_pr/github.py` — `create_pr` の本文
- `issue-to-pr/issue_to_pr/git_target.py` — `run_git` の時間切れを `GitError` にする
- `issue-to-pr/issue_to_pr/pipeline.py` — ブランチが GitHub にあると分かったことを覚え、`report_and_cleanup` に渡す
- `issue-to-pr/issue_to_pr/report.py` — ブランチの行の条件
- `issue-to-pr/tests/` の上の 3 ファイルと `test_git_target.py`
- `issue-to-pr/AGENTS.md`
- `_plugin/workflow-tools/skills/issue-to-pr-cli/SKILL.md` — 「名前が出ていても push されたとは限らない」の一文を直し、`meta.version` を上げる
- `plans/isolated-verify/rough/01-initial-idea.md` — 「PR の本文は `Closes #N` だけになる」を今の本文に合わせる

## 決定事項・注意点／落とし穴

| 決定                                                                                                           | 理由                                                                                                                          |
| -------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------- |
| PR の本文は固定の文にし、エージェントの最後の発話（`last_text`）は載せない                                     | 外部入力の影響を受けた文なので、引用と長さの上限が要る。[isolated-verify](../isolated-verify/rough/01-initial-idea.md) で扱う |
| 本文は `--body-file -` で標準入力から渡す                                                                      | 複数行の本文が Windows の引数で崩れるのを避ける。ISSUE のコメントと同じ形                                                     |
| 「GitHub にある」とみなすのは、既存の PR が見つかった、`remote_head()` が値を返した、push が成功した、のどれか | worktree の有無では、push の前の失敗と、push 済みの試行の再開を見分けられない                                                 |
| `run_git` の時間切れは、サブコマンド名だけを含む `GitError` にする                                             | 手元のパスを ISSUE に載せない決まり（AGENTS.md）に合わせる。push の時間切れも、既にある `remote_head()` の再確認に乗る        |
| 再確認でも push の成否が分からないときは、ブランチの行を出さない                                               | 無いかもしれないブランチを探させない                                                                                          |
| 標準出力の JSON の項目は増やさない                                                                             | 項目は AGENTS.md とスキルに書いた契約で、今回の目的には要らない                                                               |

- 今は、既存の PR を再利用したときと、push 済みの試行を再開したときに、worktree を作らないので成功のコメントに「作業ブランチ: None」と出る。逆に、再開が PR の作成で失敗したときは、ブランチがあるのに行が出ない。上の条件で両方とも直る。テストも足す。
- `remote_head()` の結果は、`recover()` が例外を出す前に覚える。push が失敗した後の 2 回目の結果も覚える。別のコミットが返って失敗する場合も、ブランチは GitHub にある。
- スキルには「行があれば GitHub にある。無ければ、確認できていない」と書く。ISSUE の取得や `model:` ラベルで早く失敗したときは、ブランチがあっても行は出ない。
- worktree の後片付けは、今までどおり worktree の有無で決める。ブランチの条件と混ぜない。
- 変わるのは新しく作る PR だけ。既存の PR の本文は書き換えない。

## ルール更新ポイント

- `issue-to-pr/AGENTS.md` の「結果と終了コード」: PR の本文に書くことと、作業ブランチの行を出す条件を 1〜2 行で足す。

## 作業単位

- [x] PR の本文・テスト・AGENTS.md・`isolated-verify` の記述
- [ ] `run_git` の時間切れとテスト
- [ ] 作業ブランチの行の条件・テスト・AGENTS.md・スキル

## 進め方

- **実行主体**: メインエージェント。スキルを変えるので、コミットの前にアンブレラの `changing-skills-and-tools` スキルに従って影響を確かめる。
