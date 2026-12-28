---
type: Plan Step
---

# Step 3: automation を入れて使えるようにする

## やること

- `automation init [フォルダ]`: `timer.yaml` の見本を写す。既定は `~/.config/automation/`。`github-issue.yaml` は Step 4 で足す。
- 2 つの見本の相対パス（記録とログ）を、YAML をどこに置いても困らない値にする。
- `timer.yaml` のトップレベルに `extra_path`（フォルダの一覧）を足し、ジョブと `on_change` の PATH の先頭に加える。省略すれば今と同じ。
- 登録し、スキル `automation-cli` を書く。扱うのは時刻トリガーを中心に、ISSUE トリガーは「何ができるか」までにし、PR 作成は Step 5 のスキルに任せる。

## 読むべきファイル・実行推奨Grep

**壊すと困る動きを確認するため（優先度: 高）**

- 読む: `automation/AGENTS.md` の時刻トリガーと ISSUE トリガー — 相対パスの基準、`sync` が登録を消す条件
- 読む: `automation/automation/triggers/timer/backends/{schtasks,launchd,systemd}.py` — 登録に書き込む Python と YAML のパス

**見本の値を決めるため（優先度: 高）**

- 読む: `automation/config/{timer,github-issue}.example.yaml`
- Grep: `example.yaml|\.\./data` を `automation/`・`../registry/local-configs.yaml`・`.gitignore` で

**コマンドを足す場所を確認するため（優先度: 中）**

- 読む: `automation/automation/cli.py`、`automation/tests/test_import_boundaries.py`

## 触るファイル

### 新規

- `automation/automation/setup.py` — `init` の処理
- `automation/tests/test_setup.py`
- `_plugin/workflow-tools/skills/automation-cli/{SKILL.md,README.md}`

### 変更

- `automation/automation/cli.py`、`automation/automation/triggers/timer/{config,fire}.py`、必要なら `automation/automation/runner/process.py`
- `automation/tests/timer/{test_timer_config,test_timer_cli}.py`、`automation/tests/github_issue/test_github_issue_config.py`（見本の値を固定している）
- `automation/pyproject.toml` — 依存に上限を付ける（インストールする CLI の決まり。`../maintenance/docs/tool-conventions.md`）
- `automation/config/{timer,github-issue}.example.yaml`、必要なら `.gitignore`
- `automation/README.md`・`automation/AGENTS.md`
- `../registry/{repo-tools,device-setup}.yaml`、`../docs/integrations/{cli-tools.md,justfile}`
- `README.md`、`_plugin/workflow-tools/README.md`

## 決定事項・注意点／落とし穴

| 決定                                                                   | 理由                                                                                                                                                                                                                 |
| ---------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 見本の `../data/...` をやめ、YAML と同じフォルダの下に置く値にする     | `~/.config/automation/` に写すと、`~/.config/data/` という無関係なフォルダに書く                                                                                                                                     |
| `init` は写すだけで、`sync` を呼ばない                                 | 登録は、ジョブを書いて `--dry-run` を見てからにする                                                                                                                                                                  |
| PATH は OS への登録ではなく YAML に書き、起動のたびに足す              | macOS と Linux の登録は PATH を `/usr/bin:/bin:/usr/sbin:/sbin` に固定していて、`~/.local/bin` や Homebrew の `gh`・`docker` が見つからない。登録の内容を変えると、`launchd` と `systemd` の照合に触り、再同期も要る |
| スキルでは、`sync` の前に必ず `--dry-run` を見せ、ユーザーの了承を得る | `sync` は YAML に無い登録を消す。端末全体に効く                                                                                                                                                                      |
| `timer.yaml` を端末に 1 つだけ持つことを、スキルと README の最初に書く | リポジトリごとに YAML を作って `sync` すると、互いのジョブを消し合う                                                                                                                                                 |

- 見本の値を clone の中で使ったとき、記録がコミットされる場所に出ないかを確かめる。`timer-history/` は自分で `.gitignore` を作るが、`state.db` と ISSUE のログは作らない。
- 登録には `sync` を動かした Python のパスが入る。アンブレラの `.venv` で登録した端末がインストール版に乗り換えるには、再同期が要る。両方から `sync` しないことも書く。
- 試すときに `sync` を実行しない。この端末の登録を消すおそれがあるため、確認は `sync --dry-run` と `timer run` までにする。
- 既にある `timer.yaml`・`github-issue.yaml` には触らない。

## ルール更新ポイント

- `automation/AGENTS.md`: `extra_path`、`init`、見本の置き場所の考え方。`docs/coding-conventions.md` の `automation` の例外に、設定を自動で探さない理由を足す

## 作業単位

- [x] `extra_path`
- [x] 見本の相対パスと `init`
- [x] README・スキル・登録
- [x] 別リポジトリの新しいセッションでの試行（`init` → ジョブを 1 つ書く → `timer run` → `timer history` → `sync --dry-run`）と修正

## 実行中に判明した変更

- 見本の記録とログは、YAML と同じフォルダの `data/` の下にした（`data/timer`・`data/state.db`・`data/logs`）。`automation/.gitignore` の `data/` が `config/data/` にも効くので、clone の中でもコミットされない。
- `extra_path` は `runner` の `run_command` が受け取り、実行の間だけ自分の PATH を変える。Windows の実行ファイルの検索が親の PATH を見るため。
- 試行は `claude -p`（sonnet）の新しいセッションで 1 回。導入から `sync --dry-run` まで進んだ。登録（`sync`）とスケジューラーからの起動は、この端末では試していない。macOS と Linux での `extra_path` も実機では未確認。
- 試行で足りないと分かった、Windows で動く条件（ログオン中・AC 電源）、`XDG_CONFIG_HOME`、Python の選び方を足した。

## 進め方

- **実行主体**: メインエージェント。試行は Step 2 と同じく別のセッションに任せ、`sync` を実行しないことだけは最初に伝える。
