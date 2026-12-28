---
type: Plan Step
---

# Step 4: claude-docker と issue-to-pr を入れられるようにする

## やること

- `claude-docker`: 設定と `.env` を概要の順で探す（環境変数は `CLAUDE_DOCKER_CONFIG`）。`claude-docker init` と、イメージを作る `claude-docker build` を足す。
- `issue-to-pr`: コマンド `issue-to-pr` を足す。設定と `.env` を概要の順で探す（環境変数は `ISSUE_TO_PR_CONFIG`）。`issue-to-pr init` を足す。
- `issue-to-pr --checkout <パス>`: 対象リポジトリの手元の clone を指定する。省略時は、起動したフォルダの Git ルート、`workflow/`、その親の順に、origin が `--repository` と一致するものを使う。
- `automation init` で `github-issue.yaml` も写せるようにし、見本の route を `issue-to-pr` コマンドに替える。
- 登録とスキルは Step 5。

## 読むべきファイル・実行推奨Grep

**対象の決め方と安全のための検査を崩さないため（優先度: 高）**

- 読む: `issue-to-pr/issue_to_pr/git_target.py` の `resolve_target`・`_remote_matches`、`worktree.py`、`issue-to-pr/AGENTS.md`
- 読む: `issue-to-pr/tests/{test_git_target,test_worktree,test_config,test_main}.py` — clone の位置を前提にしたテスト

**今の起動のしかたを保つため（優先度: 高）**

- 読む: `issue-to-pr/issue_to_pr/{__main__,config,environment}.py`、`claude-docker/claude_docker/{cli,config,runner}.py`
- Grep: `claude-docker:local|claude_docker\.cli|python -m issue_to_pr` をアンブレラ全体で

**テストが自動で走るようにするため（優先度: 中）**

- 読む: `../maintenance/scripts/check/run_workspace_tests.py` の `STANDALONE_DIRS`、`../maintenance/docs/uv-workspace.md` — `claude-docker` は uv workspace の外で、今は CI のテストに入っていない

## 触るファイル

### 新規

- `claude-docker/claude_docker/paths.py` — 設定と `.env` の場所。`issue-to-pr` からも名前を渡して使う
- `claude-docker/tests/{test_paths,test_cli}.py`

### 変更

- `claude-docker/claude_docker/{cli,config,runner}.py`、`claude-docker/pyproject.toml`
- `issue-to-pr/pyproject.toml` — コマンド
- `issue-to-pr/issue_to_pr/{__main__,agent,config,environment,git_target,pipeline,worktree}.py` と、対応する `issue-to-pr/tests/`
- `issue-to-pr/config.example.toml` — `worktree_root`
- 両方の `README.md`・`AGENTS.md`・見本の冒頭の説明
- `automation/config/github-issue.example.yaml` — route の `command` と `cwd`
- `automation/automation/setup.py`・`automation/tests/test_setup.py`、`automation/README.md`
- `../maintenance/scripts/check/run_workspace_tests.py` とそのテスト、`../maintenance/docs/uv-workspace.md`

## 決定事項・注意点／落とし穴

| 決定                                                                                         | 理由                                                                                                                       |
| -------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------- |
| `--checkout` を指定しても、origin の照合は必ず行う。合わなければ止まり、ほかの候補は探さない | 違うリポジトリへ push しない                                                                                               |
| `claude-docker` は、最初の引数が `init`・`build` のときだけ分け、ほかは今の書式のまま受ける  | `claude-docker --source ...` で呼んでいる手順を壊さない                                                                    |
| `python -m issue_to_pr` も残す                                                               | 動いている route の設定を書き換えずに済む                                                                                  |
| 相対の `worktree_root` は、使った設定ファイルのフォルダを基準にする                          | clone の中の設定では今と同じ場所になる。clone の外では、パッケージ基準だと利用者に場所が分からない                         |
| 見本の `worktree_root` は `~/ai-worktrees` にし、`~` を展開する                              | 今の値 `../../../ai-worktrees` を `~/.config/issue-to-pr/` に写すと、意図しない場所になる。今の `config.toml` は変わらない |
| `claude-docker build` は、clone の `claude-docker/` をビルドする。イメージ名は変えない       | エディタブルなので `Dockerfile` が必ずある。利用者がパスを知らなくてよい                                                   |

- `ISSUE_TO_PR_WORKTREE_ROOT` の相対パスも、同じ基準にする。clone の外の設定と組み合わせた人だけ結果が変わるが、今はその使い方ができないので影響しない。
- worktree が対象リポジトリの内側に入らない検査は、`--checkout` の対象に対しても効かせる。
- `issue-to-pr` は今、`claude-docker/.env` も見る。`ANTHROPIC_API_KEY` の優先順は、環境変数 → `issue-to-pr` の候補 → `claude-docker` の候補にする。無いときのエラーには、探した場所を全部出す。
- `uv tool install` は依存先のコマンドを公開しない。`build` を使うには `claude-docker` も別に入れる。README には 2 つを並べて書く。
- 見本の route は、実行ファイルの絶対パスと `--checkout` を必ず書く形にする。YAML を `~/.config/automation/` に置くと、`cwd` は Git の外になり、対象が見つからない。`gh`・`docker` の場所は `extra_path`（Step 3）に書くことも、見本のコメントに入れる。
- 保留 ref は、対象にした手元の clone の中だけにある。別の clone を `--checkout` に渡すと、push 後に中断した試行を再開できない。README と `AGENTS.md` に、同じ clone を使い続けることを書く。
- `.env` の読み方（全部の変数を環境に入れる）は変えない。`ISSUE_TO_PR_*` を `.env` に書いている人がいるため。その代わり、作業先の `.env` は候補に入れない。
- 作業ブランチと保留 ref の名前（`issue-agent/...`）は変えない。中断した試行の再開に使う。
- この端末で動いている route があれば、変更中に起動しうる。始める前に `automation timer list` で確かめる。

## ルール更新ポイント

- `issue-to-pr/AGENTS.md`: 対象 checkout の決め方と、照合を外さないこと
- `claude-docker/AGENTS.md`: 設定を探す処理を `issue-to-pr` も使うこと

## 作業単位

- [x] `claude-docker` の設定を探す処理・`init`・`build`
- [x] `issue-to-pr` のコマンド・設定・`worktree_root`
- [x] `--checkout` と、対象を探す順
- [x] README・見本の route・`automation init`
- [x] `claude-docker` のテストを CI の対象に入れる

## 実行中に判明した変更

- 失敗の詳細は ISSUE に投稿される。探した場所の一覧（手元のパス）が公開されないよう、API キーは GitHub を呼ぶ前に確かめ、無ければ終了コード 2 で止める。前は ISSUE にコメントして 1 で終わっていた。`--checkout` のエラーにもパスを書かない。
- `github-issue.yaml` は `automation init --issue` で作る。`timer.yaml` を既に持つ人も使えるように分けた。
- 相対パスの `XDG_CONFIG_HOME` は無視する。使うと、作業先の設定を読むことになるため。
- `claude-docker` のテストを CI で走らせるため、`pyproject.toml` に `dev` グループ（`pytest`）を足した。`uv.lock` も変わる。

## 進め方

- **実行主体**: メインエージェント。テストのあと、一時フォルダへ 2 つを入れ、別のリポジトリから `init` と `build` を動かす。イメージのビルドは課金なし。ISSUE の処理は Step 5 で試す。
- Docker の結合テスト（`CLAUDE_DOCKER_TEST=1`。API の応答は差し替え）も流す。
