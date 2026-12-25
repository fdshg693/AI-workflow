@./README.md

## 崩してはいけない前提

- **巡回は状態を変えない。** 移動は `goto` だけで、クリックも入力もしない。ログアウト・削除などを含む URL はたどらない（`urls.py` の `DANGEROUS_URL`）。
- **URL をコマンドの引数に渡さない。** Windows の `playwright-cli` は `.CMD` で、`&` のあとがコマンドとして実行される。`browser.py` の `script()` で JSON として埋め込み、`run-code --filename` で渡す。
- **認証の画面を記録しない。** 開いた直後に URL を確かめてから撮る。撮る間に URL が変わったら画像を捨てる。`login` で窓を渡している間は、`list` 以外のコマンドを打たない。プロファイルの中身は読まない。
- **サイトの文字列は信用しない。** 地図では `textContent` だけを使い、`innerHTML` を使わない。
- 外部のサイトでは、間隔 1 秒以上、429・503 で中止、`robots.txt` に従う。根拠は `using-playwright-cli` スキルの `references/site-recon.md`。
- 見られなかったものは、黙って落とさず地図とレポートに出す。
- **進行・合否・最短の道はプログラムが決める。** AI は、渡された材料を見て答えるだけにする。
- **AI に見せるものは、1 回ごとのフォルダ（`reviews/<ID>/work/`）に入れたものだけ。** 外は agentflow の `readable_paths` で読めなくする。サイトの文字列はプロンプトに入れず `task.md` に書く（`@パス` が展開されると、手元のファイルが読まれうるため）。

## 役割

| 役割     | 見せるもの                                                 | 見せないもの                              | プログラムが確かめること                                     |
| -------- | ---------------------------------------------------------- | ----------------------------------------- | ------------------------------------------------------------ |
| `goals`  | 画面の一覧（名前・見出し・入口からの近さ）、入口の画像     | URL                                       | 達成とする画面が実在し、入口から歩いて着けること             |
| `design` | 代表の画面の PC 幅・スマホ幅の画像、はみ出しなどの事実     | 歩いた結果                                | 画面・画像・位置が実在すること。写した文字が記録に無ければ印 |
| `walker` | 目的、今の画面の画像、リンクの表示名と場所、自分が通った道 | **地図、URL、達成とする画面、残りの歩数** | 選んだ番号があること。達成したかは、着いた画面で決める       |

- 順番は `goals` → `design` → `walker`。歩くだけで費用の上限を使い切らないよう、`design` を先に済ませる。
- `walker` が押せるのは、見えている `a` のリンクだけ。最短の道も同じリンクだけで計算する。開いていない画面・壊れたリンク・サイトの外を選んだら、元の画面に戻し、そうなったことを伝える。
- 画像は、長い辺が 2576px を超えると縮んで文字が読めなくなる（確認済み）。`material.py` で、最初の 1 画面と、その下を 2000px ごとに切って渡す。
- 上限は `config.toml`（合計の費用・時間・目的・歩数・画面の数と、役割ごとの 1 回の上限）。次の 1 回の上限を足して超えるなら始めない。費用が分からない呼び出しは、上限まで使ったものとして数える。

## 構成

| ファイル                           | 役割                                                                                            |
| ---------------------------------- | ----------------------------------------------------------------------------------------------- |
| `cli.py`                           | コマンド                                                                                        |
| `crawl.py`                         | 巡回の進行。次に開くページ、転送、ログイン切れ、止める条件                                      |
| `browser.py`・`js/`                | `playwright-cli` の呼び出しと、ブラウザの中で動くスクリプト                                     |
| `urls.py`・`signals.py`            | URL の正規化と判定、`robots.txt`・`sitemap.xml`                                                 |
| `grouping.py`                      | 似たページのまとめ。パスの形が主で、名前違いのページは本文の骨組みが似ているときだけ 1 つにする |
| `summary.py`・`mapview.py`         | 記録から地図の内容を計算し、`map.html` に埋め込む                                               |
| `settings.py`                      | `config.toml` と、サイトごとの `site.toml`                                                      |
| `review.py`                        | 評価の進行                                                                                      |
| `material.py`                      | 巡回の記録から、AI に見せる画像・リンクと最短の道を作る                                         |
| `ai.py`・`../prompts/`             | AI の呼び出し（上限、待ち、聞き直し、記録）と、役割ごとの指示                                   |
| `goals.py`・`design.py`・`walk.py` | 役割ごとの `task.md` の組み立てと、答えの検証                                                   |
| `findings.py`・`report.py`         | 指摘を 1 つの一覧にまとめて番号を振り、`report.html` に埋め込む                                 |
| `feedback.py`                      | 指摘へのユーザーの判断を残す                                                                    |
| `store.py`                         | 記録の置き場所と保存。溜めるもの（`site.json`）と 1 回の実行の証跡（`runs/`）を分ける           |

評価 1 回の記録は `data/<名前>/reviews/<ID>/`。`review.json`（結果）、`feedback.json`（ユーザーの判断。番号は評価ごとに振り直すので、必ず評価 ID と組で扱う）、`work/<番号>-<役割>/`（その 1 回に見せたもの）、`logs/`（プロンプト・答え・費用。`agentflow runs list --log-dir <そのパス>` で読める）。

`js/` で使えるのは Playwright の API だけ。`playwright-cli` 0.1.19 の `run-code` には `setTimeout` が無いので、`page.waitForTimeout` を使う（`page.evaluate` の中では使える）。`alert` が出ると結果が返らないので、`init.js` で出ないようにしている。

## テスト

```bash
uv run --package site-review --directory workflow/site-review pytest             # ブラウザは使わない
uv run --package site-review --directory workflow/site-review pytest -m browser  # 実際のブラウザ。約 1 分、課金なし
```

評価の経路は `tests/test_review.py` で、agentflow の `FakeCore` に台本を渡して通す。実 API を使うテストは無い。プロンプトを変えたら、`/catalog/` に `run --reuse` を流して確かめる（課金あり）。

`js/` と `browser.py` を変えたら `-m browser` も流す。まとめ方を変えたら、`just test-sites` の `/catalog/`（`--scope catalog/`、8 URL・4 種類が正解）と `/frames/`（`--scope frames/`、5 ページ）、`site/skills-site` でも確かめる。
