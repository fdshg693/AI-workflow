---
type: Plan Step
---

# Step 2: 自動リファクタ自身のテストを省き、結果を使い回す

## やること

- `scope.toml` のグループに、テストが読む範囲を宣言する項目を足す。書いてよいのは、自動リファクタの対象外のパスだけにする。宣言したグループは、開始時からその範囲が変わっていなければ、節目で流さない。最初に書くのは `workflow/agentflow-workflows` だけ。
- 宣言した範囲の外を読んでいないかを調べるコマンドを付け、省き始める前に確かめる。
- 変更前の結果と解析の結果を、クローンの外に保存し、同じ内容・同じ環境の run で使い回す。

## 読むべきファイル・実行推奨Grep

**宣言する範囲を決めるため（優先度: 高）**

- 読む: `{AR}/tests/conftest.py`（`maintenance/scripts` を写す所）、`{AR}/tests/test_parts.py`（`UMBRELLA_ROOT` を使う所）
- Grep: `REPO_ROOT|UMBRELLA_ROOT|parents\[`（`agentflow-workflows/src`）
- 読む: `{AR}/scope.toml` の `judge_paths`・`exclude`、`{AR}/config.py` の `Group`・`Scope.excluded`

**キーに入れるものを決めるため（優先度: 高）**

- 読む: `{AR}/testing.py` の `baselines`・`_command`、`{AR}/measure.py` の `measure`、`{AR}/workspace.py` の `tree_key`・`env`・`remove`、`{AR}/proc.py` の `clean_env`
- 読む: `{AR}/pytest_plugin/`

## 触るファイル

### 新規

- `{AR}/results.py`・`{AR}/tests/test_results.py`

### 変更

- `{AR}/scope.toml`・`{AR}/config.py` — 宣言の項目と検証
- `{AR}/cli.py` — `test` に、宣言の外を読んだファイルを挙げる指定を足す
- `{AR}/checkpoint.py` — 宣言したグループを省く
- `{AR}/testing.py`・`{AR}/measure.py` — 保存先を差し替える
- `{AR}/pytest_plugin/` — 開いたファイルの記録
- `{AR}/tests/test_parts.py`・`{AR}/README.md`・`{AR}/AGENTS.md`

## 決定事項・注意点／落とし穴

- **宣言の誤りで検査が消えないようにする。** 宣言したパスは、`exclude` か `judge_paths` のどちらかで変えられないものに限り、ほかは設定の読み込みで断る（ルートの `pyproject.toml` などは `judge_paths` にだけある）。これで、採用した変更が宣言した範囲に当たることは無い。
- **宣言していない依存は、テスト中に開いたファイルで調べる。** pytest のプラグインで、クローンの中のファイルを開いた記録を取り、宣言・自分のフォルダ・`.venv` の外にあるものを挙げる。流すのは、宣言か、そのグループのテストを変えたとき（1 回約 3〜7 分）。人が `test` コマンドで流す決まりを `AGENTS.md` に書く。子プロセスが開いたものは記録できないので、テストが起動するコマンドは読んで確かめる。
- **このグループが落ちる変更は、`main` への PR の CI で見つかる。** `umbrella-check.yml` が毎回流す。自動リファクタ自身を人が変えるときは、`AGENTS.md` の規則で全テストを流す。
- **`maintenance/scripts` は宣言しない。** `tools/textgraph` と `tools/skill-tools` を読むので、対象外のパスだけでは閉じない。
- **見つけた登録漏れは、ここでは直さない。** `maintenance/scripts` を `tools/textgraph` の利用者に足すとゲートが変わり、1 サイクルが 50 秒ほど延びて、`trial` の前後の比較もずれる。節目と `combine` の全テストが捕まえるので、報告事項にして別に決める。
- **保存する結果のキー**: `tree_key`（全リポジトリの内容。`uv.lock`・`pnpm-lock.yaml` を含む）、グループの設定、回数とカバレッジの有無、ゲートの打ち切り時間、OS とアーキテクチャ、クローンの Python・uv・node・pnpm の版、結果の形式の番号。1 つでも違えば使わない。
- **クローンの場所が結果に混ざる。** テスト名に Python の絶対パスが入るものが `workflow/agentflow` にある（`test_require_verify_runs_verify_when_all_done_at_start`）。クローンの場所を決まった文字列に置き換えて保存し、読むときに戻す。
- 失敗・打ち切り・`error` の結果は保存しない。壊れたファイルは無いものとして測り直す。同時に動く run があるので、書き込みは一時ファイルからの置き換えにする。
- **ロックに無いパッケージがある。** `runner = "uv"` のグループは、版を固定せずに `--with` で入れる。これはキーに入れられないので、保存から 7 日で捨てる。
- 保存先は `~/.local/share/auto-refactor/` の下で、クローンと見分けられる名前にする。`list` と `remove` がクローンとして扱わないことを確かめる。消してよいもので、消し方は README に書く。
- **2 回・カバレッジ付きの結果は、1 回・カバレッジなしが要る所でも使えるようにする。** 逆は使えない。そうしないと、run が保存した結果を `combine` が使えない。
- 効くのは、同じコミットから続けて run を始めるときと、そのまま `combine` するときの変更前。コミットが進むと使われない。効かない場面を補うために条件をゆるめない。

## 実行中に判明した変更

- `workflow/agentflow-workflows` の 430 件を実物のクローンで流して記録した。自分のフォルダの外で開いたのは `maintenance/` と `workflow/agentflow/` だけで、この 2 つを宣言した。残りは gitignore されたもの（`*.egg-info` と、無い `.env`）で、採用のコミットに入らないので数えない。テストが起動する子は、`git`・`ruff`・一時フォルダに写した `maintenance/scripts`・`-c` の短いスクリプトだけ。
- 記録は `test --undeclared` で出す。中で起動した別の pytest が開いたものも集める。

## ルール更新ポイント

- `{AR}/AGENTS.md` の「規則」: 結果を省いてよいのは、読む範囲が対象外で閉じると確かめたグループだけ。宣言を足すときの確かめ方
- `{AR}/README.md`: 結果の保存先、使われる条件、消し方

## 作業単位

- [x] 宣言の項目と、宣言の外を読んだファイルを挙げるコマンドを足し、`workflow/agentflow-workflows` で確かめる。まだ省かない（テスト: 対象になりうるパスの宣言を断る、宣言の外を読むと挙がる）
- [ ] 宣言したグループを節目で省く（テスト: 範囲が変わっていれば流す）
- [ ] 変更前の結果と解析の結果をクローンの外に保存する（テスト: 内容・設定・環境のどれかが違えば使わない、場所の違うクローンで使える、失敗は保存しない、期限切れは使わない）

## 進め方

メインが進める。宣言の外を読むファイルの調査だけは、読み取り専用のサブエージェントに頼んでもよい。
