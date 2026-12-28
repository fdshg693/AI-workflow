---
type: Plan
status: implementing-in-progress
steps: # 上から実行順。1 つが 1 コミット
  attempts-list: done # 読むだけで記録を開く口と、attempts list
  poll-dry-run: done # 判定を本番と共有し、poll --dry-run を足す
  update-skills: done # issue-to-pr の README と使い方スキルを合わせる
  wrap-up: paused
---

# ISSUE トリガーに下見と試行の一覧を足す 実装プラン

## やること

`automation issue poll` は、実行すると route のコマンド（見本では課金と PR の作成を伴う `issue-to-pr`）まで進む。起動する前に中身を確かめられるようにする。題材は、利用者が 3 つの候補から選んだ。

- **`poll --dry-run --config <yaml>`**: 次の `poll` で起動する ISSUE と、飛ばす ISSUE（未認可・試行済み・件数の上限）を、理由つきで表示する。コマンドを起動せず、試行も記録しない。
- **`attempts list --config <yaml>`**: 試行の記録を、番号を知らなくても一覧できるようにする。

使うのは、手動で `poll` を試す人、定期実行に載せる前に設定を確かめる人、利用者に了承を求める前の AI エージェント。

対象外: `issue-to-pr` 本体の dry-run、失敗の通知、費用の記録、GitHub への書き込み、`poll` の終了コードと本番の動きの変更。

## 読むべきファイル・実行推奨Grep

**本番の動きを変えずに判定を分けるため（優先度: 高）**

- 読む: `automation/automation/triggers/github_issue/poll.py` — 判定の順（番号 → 認可 → 試行の記録）と、件数の上限で止まる場所
- 読む: `automation/tests/github_issue/test_github_issue_poll.py` — `poll._process_issue` を直接呼び、`poll.run_command` を差し替えている。同時に 2 周期を動かすテストもある

**読むだけの開き方と表示をそろえるため（優先度: 高）**

- 読む: `automation/automation/triggers/timer/history.py` の `_read` — DB が無ければ空、あれば `mode=ro` で開く
- 読む: `automation/automation/triggers/timer/cli.py` の `show_history`・`_local`・`_outcome` — 時刻と結果の書き方
- 読む: `automation/automation/triggers/github_issue/attempts.py`・`cli.py`

**文書を直すため（優先度: 中）**

- 読む: `_plugin/workflow-tools/skills/issue-to-pr-cli/SKILL.md` の「起動の前に了承を得る」と「2. ラベルを付けた ISSUE を 1 回だけ処理する」
- Grep: `issue poll|attempts show|attempts reset|--dry-run`（`automation/`・`issue-to-pr/`・`_plugin/` の Markdown）

## 触るファイル

新規ファイルは無い。

**attempts-list**

- `automation/automation/triggers/github_issue/attempts.py` — 全件を読む、読むだけの口。試行済みの判定は poll-dry-run で、この口の結果から番号の集合を作って行う（口は増やさない）
- `automation/automation/triggers/github_issue/cli.py` — `attempts list`
- `automation/tests/github_issue/test_github_issue_attempts.py`・`test_github_issue_cli.py`
- `automation/README.md`・`automation/AGENTS.md` の「ISSUE トリガー」 — `attempts list`

**poll-dry-run**

- `automation/automation/triggers/github_issue/poll.py` — 判定の共有と下見
- `automation/automation/triggers/github_issue/cli.py` — `--dry-run`
- `automation/tests/github_issue/test_github_issue_poll.py`・`test_github_issue_cli.py`
- `automation/README.md`・`automation/AGENTS.md` の「ISSUE トリガー」 — 下見

**update-skills**

- `issue-to-pr/README.md` — 「ラベルから起動する」の手順 4 で、`poll` の前に下見を挟む
- `_plugin/workflow-tools/skills/issue-to-pr-cli/SKILL.md`
  - 「起動の前に了承を得る」の「`--dry-run` は無い」
  - 「2. ラベルを付けた ISSUE を 1 回だけ処理する」: コマンド例の `gh issue list` と `poll` の間に下見、`attempts show` の前に `attempts list` を足す。結果の見方の箇条書きに、番号が分からなければ `attempts list` で探し、ログのパスは `attempts show` で見ると書く
- `_plugin/workflow-tools/skills/issue-to-pr-cli/README.md`
  - 「なぜこのスキルがあるか」の「`--dry-run` は無い」
  - 「情報源と保守」（下の「ルール更新ポイント」）
- `_plugin/workflow-tools/skills/automation-cli/SKILL.md` — 「ISSUE をきっかけに動かす」に、課金なしで下見できることを 1 文足す

次は、コミットのフックが更新する。手では直さない。

- `automation/pyproject.toml` の版（attempts-list・poll-dry-run）と `issue-to-pr/pyproject.toml` の版（update-skills）。文書だけの変更でも上がる
- `_plugin/workflow-tools/skills/CATALOG.md`

版が上がるコミットは、パスを付けると（`git commit -- <path>`）フックが止める。ファイルをステージし、パスを付けずにコミットする。

## 決定事項

| 決定                                                                                                                                          | 理由                                                                                                                                                                         |
| --------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 番号の検証・認可・試行済みの判定は、本番と下見で同じ関数を通す。違うのは、試行を「記録する」か「見るだけ」か                                  | 判定がずれると、下見を見て了承した内容と違うものが起動する                                                                                                                   |
| 共有する関数は判定の結果だけを返す。ログは本番側、`[dry-run]` の行は下見側が出す。下見では `poll` の INFO のログを出さない                    | 関数の中でログを出すと、下見で同じ内容が二重に出る。本番のログの文言は変えない                                                                                               |
| 下見は、判定できた ISSUE から 1 行ずつ表示する。途中で `gh` が失敗したら、それまでの行を残し、集計の行は出さずにエラーと終了コード 1 で終わる | 本番も、先の ISSUE を起動した後に次の `gh` で失敗することがある。全件を集めてから表示すると、起動する ISSUE が見えない                                                       |
| 本番の「記録してから 1 件ずつ起動する」順は変えない。既存のテストは書き換えずに通す                                                           | 二重起動の防止がこの順に依存する。先に全件を判定してから起動する形にすると、起動していない ISSUE まで試行済みになる                                                          |
| 下見は、上限に達した後も残りの ISSUE と route を判定する。本番は今のとおり止まる                                                              | 「上限で次回以降」と「そもそも未認可」を見分けられる。起動する ISSUE は変わらない                                                                                            |
| 下見で、起動する・試行済み・上限と決まった ISSUE は、後の route では出さない。未認可だけはラベルごとに出す                                    | 前の 3 つは ISSUE ごとに決まる。認可はラベルごとなので、先の route で未認可でも後の route で起動することがある（本番も同じ）。このときは「飛ばす」と「起動する」の両方に出る |
| 集計の「飛ばす」は、表示した行の数（ラベルごと）にする。「起動する」は ISSUE の数と同じになる                                                 | 上の行と数が合う。ISSUE 単位で数えると、両方に出る ISSUE の扱いが読み手に伝わらない                                                                                          |
| 番号が不正な検索結果は、下見では標準エラーに警告を出し、`[dry-run]` の行にも集計にも入れない                                                  | 示せる番号が無い。本番も警告して飛ばすだけ                                                                                                                                   |
| 読むだけの口は、`AttemptStore` の作成を通らない。DB が無ければ試行なし、あれば `mode=ro` で開く                                               | `AttemptStore` は作るだけでフォルダと DB と表ができる。下見で設定のパスが間違っていても、何も残さない                                                                        |
| 下見の終了コードは、起動する ISSUE が無くても 0。設定・`gh`・DB のエラーは 1（上限の後の `gh` の失敗も含む）                                  | `poll` と同じ                                                                                                                                                                |
| 一覧は新しい順に全件を出す。件数を絞るオプションは付けない                                                                                    | 1 ISSUE に 1 行しか増えない                                                                                                                                                  |
| 表のスキーマは変えない                                                                                                                        | 旧 `state.db` を引き継ぐ決まりがある（`automation/AGENTS.md`）                                                                                                               |
| `gh issue list` の件数（既定の 30 件）は、今回は変えない。`automation/AGENTS.md` に制限として書く                                             | 増やすと、本番で起動する ISSUE と、1 周期の時間（試行済みの ISSUE にも毎回 `gh` を呼ぶ）が変わる。下見は同じ検索を使うので、`poll` とは一致する                              |

表示の形（文言は実装で整えてよい）:

```text
[dry-run] 起動する: #12 (label=tool:claude-code)
[dry-run] 飛ばす: #13 (label=tool:claude-code) 未認可（ラベルを付けた人: outsider）
[dry-run] 飛ばす: #9 (label=tool:claude-code) 試行済み
[dry-run] 飛ばす: #14 (label=tool:claude-code) 1 周期の上限（1 件）に達したため次回以降
[dry-run] 起動する 1 件 / 飛ばす 3 件（ラベルごと）

2026-12-28 10:00:00 #9: 失敗 / command exited with code 1
2026-12-28 09:00:00 #8: 終了の記録なし（実行中か中断）
```

## 注意点・落とし穴

- `cli.py` の例外処理は `sqlite3.Error` を受けていない。下見と一覧では、壊れた DB や表の無い DB でも、トレースバックではなく「エラー: …」と終了コード 1 にする。
- トリガー同士は import できない（`tests/test_import_boundaries.py`）。時刻と結果の書き方は timer に合わせるが、関数は使い回さない。
- 下見は、上限の後も ISSUE ごとに `gh` を呼ぶ。ラベルの付いた ISSUE が多いと時間がかかる。本番が呼ばない所なので、そこで `gh` が失敗すると、`poll` は成功するのに下見だけが 1 で終わることがある。`automation/README.md` に書く。
- 下見の結果は、その時点のもの。`poll` までにラベルや ISSUE が変わったり、別の `poll` が動いたりすれば変わる。README とスキルに書く。
- 下見の「起動する」は、ISSUE を選ぶ判定だけを表す。route の実行ファイルや `--checkout` のパスは確かめない。見本の `/path/to/issue-to-pr` が残っていても「起動する」と出て、本番では起動に失敗し、試行済みになる。`automation/README.md`・`issue-to-pr/README.md`・`issue-to-pr-cli` の SKILL.md に書き、SKILL.md の「その YAML の中身」の確認は残す。
- 下見に ISSUE の題名は出ない（検索が番号しか取らない）。スキルでは、題名を見せるための `gh issue list` を残し、そのうえで下見を足す。
- スキルの「`--dry-run` は無い」は、`issue-to-pr` には無く、`automation issue poll` にはある、と直す。下見に課金と書き込みは無いので、了承は要らない。`poll` の前の了承は、これまでどおり外さない。
- 端末の `automation` が古いと、`--dry-run` は「No such option」で止まる（何も起動しない）。スキルには、このとき `--dry-run` を外して実行せず、更新を案内するよう書く。
- `SKILL.md` を変えたら `meta.version` を上げる。
- [installable-workflows-followups の Step 5](installable-workflows-followups/05-linux-scheduler-check.md) も `automation/README.md` を直す。節が違うので順序は問わないが、先に進んでいたら最新の内容に重ねる。

## ルール更新ポイント

- `automation/AGENTS.md` の「ISSUE トリガー」:
  - attempts-list: `attempts` のコマンドの行とファイル分担に `list` を足す。一覧は読むだけで、フォルダや DB を作らないこと
  - poll-dry-run: 下見の動き（本番と同じ判定、上限の後も続けること、複数ラベルの扱い、何も作らないこと）と、`gh issue list` が 1 ラベル 30 件までしか返さないこと
- `_plugin/workflow-tools/skills/issue-to-pr-cli/README.md` の「情報源と保守」: SKILL.md を直すきっかけに、下見の動きと出力を足す

## 進め方

- **実行主体**: メインエージェントが `steps` の順に進める。
- **自動テスト**: `gh` と runner は差し替える。アンブレラのルートで `uv run --locked pytest workflow/automation/tests`（2026-12-28 の時点で 219 passed・61 skipped）。確かめること:
  - attempts-list: 0 件・成功・失敗・終了の記録なしの表示、新しい順、DB が無いときにフォルダも作らないこと、壊れた DB で終了コード 1
  - poll-dry-run（下見の表示）:
    - 先の route で未認可、後の route で起動となる ISSUE は、両方の行に出て、集計は「起動する 1 件 / 飛ばす 1 件」。2 つの route で未認可なら「飛ばす 2 件」
    - 2 つ目の route の検索が失敗しても、1 つ目の「起動する」の行は出て、終了コードは 1
    - 番号が不正な検索結果は、集計に入らない
    - `poll` の INFO のログが混ざらない
  - poll-dry-run（本番との一致と、読むだけであること）: コマンドを起動しない。DB が無ければ作らず、あれば中身を変えない。未認可・試行済み・上限の理由が出る。複数ラベルの ISSUE の「起動する」は 1 回だけ。同じ条件（未認可・試行済み・複数ラベル・上限を混ぜる）で、下見の「起動する」と、続けて動かした `poll` が起動するものが、番号・ラベル・順番まで一致する
- **実物での確認**（poll-dry-run の最後。課金と GitHub への書き込みは無い）: 非公開の `fdshg693/issue-to-pr-trial` には `tool:claude-code` の付いた open の ISSUE #2 がある（2026-12-28）。リポジトリの外の一時フォルダに YAML を作り、そのラベルの route を、引数を表示するだけのコマンド（見本の `tool:echo` と同じもの）にする。`issue-to-pr` は書かない。下見 → `data/` ができていないこと → `poll` → `attempts list` → もう一度下見で「試行済み」、の順に見る。ISSUE が無くなっていたら、ラベルや ISSUE を作らず、下見だけを確かめて報告する。

## 報告事項

- [x] `poll` は、1 つのラベルにつき新しい 30 件までしか ISSUE を見ない。試行済みで open のままの ISSUE が 30 件を超えると、それより古い ISSUE は起動されない（プラン作成時） → ルールに追記: `automation/AGENTS.md` と `automation/README.md` の「ISSUE トリガー」（poll-dry-run で記載済み）。件数は変えない（決定事項）
- [x] `attempts show` は、ヘルプに「読み取り専用」とあるが、DB が無いとフォルダと DB を作る（プラン作成時） → ルールに追記: `automation/AGENTS.md` の「ISSUE トリガー」。コードは今回の範囲外なので直さない
- [x] 別の人の未追跡ファイル `agentflow-workflows/dogfood/memo-tmp.md` が、2026-12-28 21:57 ごろ（アンブレラのポインタ更新のコミット中の時刻）に無くなった。poll-dry-run の担当はステージも削除もしておらず、原因は分からない。Git に入っていないので戻せない。読んだ時点の内容は「別の人の作業メモ（書きかけ）。」の 1 行（poll-dry-run） → 報告のみ（最後のステップの時点でも、ファイルは無いまま）

## 完了記録

- poll-dry-run の確認（2026-12-28）: `workflow/automation/tests` は 235 passed・61 skipped。`fdshg693/issue-to-pr-trial` の #2 で、引数を表示するだけの route を使い、下見で「起動する」（`data/` はできない）→ `poll` が同じ #2 を起動して成功 → `attempts list` に「成功」→ 再下見で「試行済み」を確かめた。計画との差分は無い。
- update-skills の確認（2026-12-28）: 4 ファイルを直し、下見の説明を `poll.py`・`cli.py` の出力と照らした。影響範囲の列挙で出る下流は `issue-to-pr-cli` だけで、直し済み。`plans` の lint は 0 件。計画に足したのは、SKILL.md の「open の ISSUE をすべて見て」を「新しい順に 30 件まで」に直したことと、下見が終了コード 1 で終わったときは出た行だけで了承を取らないこと。
- 完了した範囲（2026-12-28）: `attempts list`、`poll --dry-run`、`issue-to-pr` の README と使い方スキル 2 つの更新。`issue-to-pr` 本体の dry-run、失敗の通知、費用の記録、GitHub への書き込み、`poll` の終了コードと本番の動きの変更はしていない。最後の確認で `workflow/automation/tests` は 237 passed・61 skipped。計画との差分は、上の update-skills の 2 点と、レビューの指摘で足したテスト 1 件と README の 1 行（30 件の制限）。
