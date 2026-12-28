---
type: Plan Step
---

# Step 1: site-review の設定と記録を clone の外に置く

## やること

どのフォルダで `site-review` を起動しても、設定が見つかり、記録が決まった場所に溜まるようにする。

- 設定: 概要の順で探す（作業先の `.site-review/` も見る）。環境変数は `SITE_REVIEW_CONFIG`。
- 記録: `--data` → 環境変数 `SITE_REVIEW_DATA` → clone の中の `data/`（サイトの記録が既にあるときだけ） → 端末共通の場所（Windows は `%LOCALAPPDATA%\site-review`、ほかは `~/.local/share/site-review`）。
- `site-review init`: 見本を `~/.config/site-review/config.toml` に写す。`--project` を付けると作業先の `.site-review/` に写す。

## 読むべきファイル・実行推奨Grep

**手本を確認するため（優先度: 高）**

- 読む: `agentflow/src/agentflow/common/paths.py` — 探す順、`XDG_CONFIG_HOME`、見つからないときの文、`.gitignore` の書き方
- 読む: `site-review/site_review/profiles.py` — OS ごとの端末共通の場所の決め方

**差し替える場所を確認するため（優先度: 高）**

- 読む: `site-review/site_review/{cli,settings,store}.py`
- Grep: `\bDATA\b|DEFAULT_CONFIG|\bPROJECT\b` を `site-review/` で — `PROJECT` は `prompts/` と見本の場所にも使っている
- Grep: `resolve\(\)|as_posix|str\(` を `site-review/site_review/` で — 記録の JSON・HTML に絶対パスが残るか。残るなら、移した記録が読めるかを確かめる

## 触るファイル

### 新規

- `site-review/site_review/paths.py` — 設定と記録の場所
- `site-review/tests/{test_paths,test_run_command}.py`

### 変更

- `site-review/site_review/{cli,settings,store,ai,ledger,browser}.py`
- `site-review/tests/{conftest,test_cli,test_review}.py`
- `site-review/config.example.toml` — 冒頭の `cp` の説明に `init` を足す
- `site-review/README.md`・`site-review/AGENTS.md`
- `docs/coding-conventions.md`

## 決定事項・注意点／落とし穴

| 決定                                                                              | 理由                                                                                                                                     |
| --------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| 記録は作業先ごとではなく、端末に 1 か所                                           | 台帳はサイトごとに溜める。直すリポジトリと評価するフォルダが違っても、同じ台帳が続く                                                     |
| `init --project` は、`.site-review/` に中身が `*` の `.gitignore` も作る          | 作業先の `.gitignore` に触らずに、設定がコミットされるのを防ぐ（`agentflow` と同じ）                                                     |
| clone の中の `data/` に記録があれば、そこを使い続ける。自動でも案内でも移させない | 今の使い方が変わらない。エディタブルなので、どこから起動しても同じ場所に溜まる。移したい人は、フォルダを移せば次から端末共通の場所になる |
| `--data` を `--help` に出す                                                       | 今は隠してある。場所を選べることが分からない                                                                                             |

- `data/<名前>/` には、記録だけでなく `site.toml`（AI に見せない画面の `hide`）も入っている。場所を黙って切り替えると、`hide` が外れて隠していた画面が Claude に送られ、台帳も空から始まる。この端末の `ai-bot` には実際に `hide` がある。
- 使っている記録の場所も、設定と同じく起動時に 1 行出す。
- テストが端末の本物の設定や記録を読み書きしないよう、`conftest.py` で環境変数とホームを一時フォルダに向ける。
- `map` は設定なしで動く。この性質を保つ（設定を探すのは `run` だけ）。
- 認証（`ANTHROPIC_API_KEY` か claude CLI のログイン）は変えない。

## ルール更新ポイント

- `site-review/AGENTS.md`: 設定と記録の場所。`data/<名前>/` と書いてある所を直す
- `docs/coding-conventions.md` の 1: 「他のリポジトリから使うものは、clone の外の設定を先に探す。他人が書けるリポジトリを対象にするものは、作業先の設定を読まない」を、`agentflow-workflows` だけの例外から一般の決まりに書き換える

## 作業単位

- [x] 設定を探す順と、使った設定の表示
- [x] 記録の置き場所
- [x] `init` と、README の「別のリポジトリで使う」

## 実行中に判明した変更

- `node` が mise の shim 経由だと、`map` がブラウザを開いた所で止まり続けた（変更前のコードでも同じ）。残ったブラウザの常駐プロセスが出力のパイプを握るため。`browser.py` で、出力を一時ファイルで受けるように直した。
- clone の中の `data/` は、`site.json` だけでなく `site.toml` があるときも使い続ける。巡回の前に `hide` だけを書いたサイトを見落とさないため。
- 記録に残る絶対パスは、ログと `exports/` の Markdown だけ。読み直すファイルには無いので、フォルダを移しても続けられる。
- README の導入手順は `uv tool install --editable` で書いた。`skill-tools tools install site-review` は、Step 2 で登録したら書き換える。

## 進め方

- **実行主体**: メインエージェント。最後に、一時フォルダへエディタブルインストールし、別のリポジトリから `init`・`map`・`list` を動かす（課金なし。`map` は `just test-sites` の手元のサイトに向ける）。
