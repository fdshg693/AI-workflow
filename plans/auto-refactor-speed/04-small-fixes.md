---
type: Plan Step
---

# Step 4: 同じコードを触る小さな修正

## やること

`auto-refactor-followups` のラフプランから移した 3 件を直す。

- `run`・`create` の「進行中のプランが対象外の一覧に無い」警告を、対象のパッケージと重なるプランだけにする。
- `report.md` の「守っているテスト」を、「仕様が挙げたテスト」と分かる見出しにする。
- 「テストが見逃した不具合」の行番号が、変更前のものだと書く。

## 読むべきファイル・実行推奨Grep

**警告の材料を確かめるため（優先度: 高）**

- 読む: `{AR}/config.py` の `plan_warnings`、`{AR}/cli.py` の `_create`・`_create_for`・`_focus`
- Grep: `plan_warnings|守っているテスト|見逃した不具合`（`{AR}`・`{U}/maintenance`）

**行番号の出どころを確かめるため（優先度: 中）**

- 読む: `{AR}/guard.py` の見逃しの名前の作り方、`{AR}/cycle.py` の `attention` に足す所

## 触るファイル

### 変更

- `{AR}/config.py`・`{AR}/cli.py`・`{AR}/report.py`、文言の出どころによって `{AR}/cycle.py`・`{AR}/guard.py`
- `{AR}/tests/test_parts.py`・`{AR}/tests/test_cli.py`・`{AR}/tests/test_loop_parts.py`
- `{AR}/README.md`、`{U}/maintenance/docs/auto-refactor.md` の「限界」、`running-auto-refactor` スキルの警告の説明

## 決定事項・注意点／落とし穴

- **重なりは、プランの本文に対象のパッケージのパスが出てくるかで判定する。** サブモジュールのプランは、そのリポジトリからの相対パスで書かれるので、両方の形で探す。書き方が違えば見つからないので、重ならなかったプランは件数だけを 1 行で出し、黙って消さない。
- 対象を指定しない run と `create` は、対象が決まっていない。名前を並べず、件数と一覧の見方（`just plans`）を 1 行で出す。
- 「終わったプランが対象外の一覧に残っている」は件数が少なく、直す必要があるものなので、今のまま出す。
- 見出しと説明だけを変え、レビューの答えの項目名（`evidence` のキー）は変えない。プロンプトを変えると `trial` の測り直しが要る。

## ルール更新ポイント

- `{U}/maintenance/docs/auto-refactor.md` の「限界」から、見出しで分かるようになった分の補足を外す

## 作業単位

- [ ] 警告を、対象と重なるプランだけにする
- [ ] `report.md` の見出しと、行番号の説明を直す

## 進め方

メインが進める。ほかのステップに依存しないので、`{AR}` を触れる間ならいつでもよい。
