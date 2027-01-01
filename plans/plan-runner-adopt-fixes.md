---
type: Plan
status: implementing-in-progress
steps: # 上から実行順
  uncommitted-plan: done # 未コミットのプランを「ほかの人のもの」と伝えない
  status-in-shape: done # 要る形の見本と文書に status を足す
  wrap-up: in-progress
---

# plan_runner の手書きプラン引き取りの残り 2 件 実装プラン

## やること

`plan_runner --plan` で手書きのプランを引き取るときの、次の 2 点を直す。どちらも使い方スキルを実装と照らし合わせて見つかり、ユーザーが直すと決めた（2027-01-01）。

1. **未コミットのプラン**: 引き取るときの未コミットの変更（`Record.preexisting`）にプラン自身も入り、書き込む役の指示文に「始める前からあった未コミットの変更（ほかの人のもの。触らない）」として載る。同じ役にプランの更新とコミットも頼むので、指示が矛盾する。プランを一覧から除き、プランの未コミットの変更は自分の作業としてコミットするように伝える。
2. **`status` の案内**: 起動時に表示する要る形（`plan_file.SHAPE`）と `docs/workflows.md` に `status` が無い。そのとおりに書くと、承認の前に `revise` が 1 回余分に動き、費用がかかる。始める前のプランは `status: ready` にすると示す。`steps` はあるが `status` のせいで `revise` に回るときも、起動時に知らせる。

## 読むべきファイル・実行推奨Grep

**一覧の作り方と載せ方を確かめるため（優先度: 高）**

- 読む: `agentflow-workflows/src/agentflow_workflows/plan_runner/git_state.py` の `changed_files`
- 読む: 同 `plan_runner.py` の `open_record`（`preexisting`）と `call`（`dirty`）
- 読む: 同 `prompts.py` の `_WRITES`・`_dirty_sections`

**`status` の効き方を確かめるため（優先度: 中）**

- 読む: 同 `stage.py` の `next_stage`、`plan_file.py` の `SHAPE`
- Grep: `SHAPE` — 表示と指示文の両方で使う

## 触るファイル

- `plan_runner/git_state.py` — `changed_files` に、除くパスを渡せるようにする
- `plan_runner/plan_runner.py` — `open_record` と `call` で、プラン（フォルダ方式はフォルダ）を除く
- `plan_runner/prompts.py` — プランの未コミットの変更の扱いを `_WRITES` に 1 行、`planning-` のままにする場合を `_MISSING_STEPS` に足す
- `plan_runner/plan_file.py` — `SHAPE` に `status` を足す
- `plan_runner/record.py` — `preexisting` の説明
- `plan_runner/test_plan_runner.py`、`plan_runner/AGENTS.md`、`agentflow-workflows/docs/workflows.md`
- `_plugin/workflow-tools/skills/agentflow-cli/SKILL.md` — 「コミットしてから渡す」を、直った版に合わせ、`meta.version` を上げる（`wrap-up` の前、`status-in-shape` で行う）

## 決定事項

| 決定                                                                   | 理由                                                                                                           |
| ---------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------- |
| 除くのは Git の pathspec（`:/` と `:(exclude,literal)<プラン>`）で行う | 出力の文字列を比べると、ルートからのパスと作業フォルダからのパスの違いや、フォルダにまとまった表示を取り違える |
| 未追跡のファイルを 1 つずつ出す `--untracked-files=all` は使わない     | 大きな未追跡フォルダがあると、一覧が指示文を埋める                                                             |
| `dirty`（始めた後に増えた変更）からもプランを除く                      | 「ほかの人の変更かもしれない」と伝えることになり、同じ矛盾が残る                                               |
| `status` が `ready` でないプランを `revise` に回す動きは変えない       | 書きかけのプランを、そのまま承認に出さないため                                                                 |

## 注意点・落とし穴

- プランの隣にほかの未追跡ファイルもあると、Git は親フォルダ（`plans/`）にまとめて出すので、pathspec では除けない（実際に確かめた）。`_WRITES` の文で「一覧のフォルダに含まれていても、プランは自分の作業」と書いて補う。
- 依頼から始めた実行では、最初はプランが無い。`open_record` では除くものが無く、`call` ではプランができた後だけ除く。
- `SHAPE` は、`steps` の無いプランを直す `revise` の指示文にも載る。途中まで進んだプランでは `status` が `ready` ではないので、見本に「始める前は ready、途中なら implementing- で始まる値」と添え、`_REVISE` の指示と食い違わせない。
- 続きの起動で使う古い記録の `preexisting` にはプランが残る。`_WRITES` の文で足りるので、記録の移行はしない。
- プランが作業フォルダ直下の `00-overview.md` だと、プランのフォルダは作業フォルダ自身になる。フォルダごと除くと、ほかの人の変更まで全部消えるので、このときは概要のファイルだけを除く。
- `_WRITES` は、コミットしない `draft`・`propose` にも付く。「コミットを頼まれた回に含める」と条件を付ける。
- 前からあった未追跡フォルダ（`plans/`）は、中のプランをコミットすると `plans/notes.md` のように個別に出る。前からあった分と見分けるため、`/` で終わる項目は前方一致で見る。

テスト: 単一ファイルとフォルダ方式でプランが一覧に出ずほかの変更は残る、作業フォルダがリポジトリのサブフォルダ、作業フォルダ直下の `00-overview.md`、記号入りの名前、フォルダにまとまった前からの変更。

## ルール更新ポイント

- `plan_runner/AGENTS.md`: 「引き取るプランに要る形」に `status` を、「プランごとの記録」の未コミットの変更に「プラン自身は除く」を足す。「変更するとき」の、指示文に写す例外（`steps` の値だけ）に、形の見本の `status` を足す
- `docs/workflows.md`: 手で書いたプランに要る形に `status: ready` を、未コミットの変更の説明に「プラン自身は除く」を足す

## 進め方

- **実行主体**: メインエージェント。実 API は呼ばない。
- 検証（アンブレラのルートから）: `uv run --directory workflow/agentflow-workflows pytest --ignore src/agentflow_workflows/auto_refactor`（約 30 秒）。`auto_refactor` は `plan_runner` を使わないので流さない。

## 報告事項

なし（実行中に気づいたことは、その場で直した）。

## 完了記録

- **完了範囲**: 未コミットのプランを「ほかの人のもの」と伝えないようにした（0.3.59）。要る形の見本・起動時の案内・文書に `status: ready` を足した（0.3.60）。スキルは 1.4.3。
- **検証結果**: `agentflow-workflows` の `auto_refactor` 以外の 427 件が成功。実 API での起動は、課金されるので行っていない。
- **計画との差分**: `planning-*` の `status` を案内どおりに直して起動し直しても、古い記録のせいで作成とレビューが動くと差分レビューで分かり、役が結果を残す前なら `status` を見直すようにした。
