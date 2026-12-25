@./README.md

## 崩してはいけない前提

- **巡回は状態を変えない。** 移動は `goto` だけで、クリックも入力もしない。ログアウト・削除などを含む URL はたどらない（`urls.py` の `DANGEROUS_URL`）。
- **URL をコマンドの引数に渡さない。** Windows の `playwright-cli` は `.CMD` で、`&` のあとがコマンドとして実行される。`browser.py` の `script()` で JSON として埋め込み、`run-code --filename` で渡す。
- **認証の画面を記録しない。** 開いた直後に URL を確かめてから撮る。撮る間に URL が変わったら画像を捨てる。`login` で窓を渡している間は、`list` 以外のコマンドを打たない。プロファイルの中身は読まない。
- **サイトの文字列は信用しない。** 地図では `textContent` だけを使い、`innerHTML` を使わない。
- 外部のサイトでは、間隔 1 秒以上、429・503 で中止、`robots.txt` に従う。根拠は `using-playwright-cli` スキルの `references/site-recon.md`。
- 見られなかったものは、黙って落とさず地図に出す。

## 構成

| ファイル                   | 役割                                                                                            |
| -------------------------- | ----------------------------------------------------------------------------------------------- |
| `cli.py`                   | コマンド                                                                                        |
| `crawl.py`                 | 巡回の進行。次に開くページ、転送、ログイン切れ、止める条件                                      |
| `browser.py`・`js/`        | `playwright-cli` の呼び出しと、ブラウザの中で動くスクリプト                                     |
| `urls.py`・`signals.py`    | URL の正規化と判定、`robots.txt`・`sitemap.xml`                                                 |
| `grouping.py`              | 似たページのまとめ。パスの形が主で、名前違いのページは本文の骨組みが似ているときだけ 1 つにする |
| `summary.py`・`mapview.py` | 記録から地図の内容を計算し、`map.html` に埋め込む                                               |
| `store.py`                 | 記録の置き場所と保存。溜めるもの（`site.json`）と 1 回の実行の証跡（`runs/`）を分ける           |

`js/` で使えるのは Playwright の API だけ。`playwright-cli` 0.1.19 の `run-code` には `setTimeout` が無いので、`page.waitForTimeout` を使う（`page.evaluate` の中では使える）。`alert` が出ると結果が返らないので、`init.js` で出ないようにしている。

## テスト

```bash
uv run --package site-review --directory workflow/site-review pytest             # ブラウザは使わない
uv run --package site-review --directory workflow/site-review pytest -m browser  # 実際のブラウザ。約 1 分、課金なし
```

`js/` と `browser.py` を変えたら `-m browser` も流す。まとめ方を変えたら、`just test-sites` の `/catalog/`（`--scope catalog/`、8 URL・4 種類が正解）と `/frames/`（`--scope frames/`、5 ページ）、`site/skills-site` でも確かめる。
