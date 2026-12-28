# workflow/

単なる CLI 利用を超えた、手元で組み替えて使うカスタマイズ可能なワークフローの置き場。AI コーディングツールの CLI ラッパー、Docker での隔離実行、トリガーで起動する自動実行などを置く。

`tools/` の配布 CLI と違い、ここには、この場所で動かすものと、別の環境に入れて使うものの両方を置く。別の環境で使うもの（現在は `agentflow-workflows`・`automation`・`claude-docker`・`issue-to-pr`・`site-review`）は、`registry/repo-tools.yaml` への登録、clone の外に置ける設定、使い方スキル（[`_plugin/workflow-tools`](_plugin/workflow-tools/README.md)）の 3 つを揃える。揃わないものは、この場所で動かすものとして、その README に書く。基準の全文はアンブレラの `maintenance/docs/repo-layout.md` の「置き場所の判定基準」。

## 規約

- [コーディング規約](docs/coding-conventions.md) — モデル・プロバイダは各ワークフローの `config.toml` で一元管理し、Git には `config.example.toml` だけを置く。ほか、上限値・権限・プロンプト・ログ・テストの書き方

## 中身

別の環境で使えるものと、入口のスキル。入れ方は、どれも `skill-tools tools install <コマンド>` と `skill-tools skills install <スキル>`。

| 目的                            | コマンド                                                                 | スキル                                                                    |
| ------------------------------- | ------------------------------------------------------------------------ | ------------------------------------------------------------------------- |
| AI に TODO やプランを進めさせる | `agentflow-workflows`                                                    | [agentflow-cli](_plugin/workflow-tools/skills/agentflow-cli/SKILL.md)     |
| サイトの地図を作り、評価する    | `site-review`                                                            | [site-review-cli](_plugin/workflow-tools/skills/site-review-cli/SKILL.md) |
| コマンドを定期実行する          | `automation`                                                             | [automation-cli](_plugin/workflow-tools/skills/automation-cli/SKILL.md)   |
| ISSUE から PR を作る            | `issue-to-pr`・`claude-docker`（ラベルから起動するなら `automation` も） | [issue-to-pr-cli](_plugin/workflow-tools/skills/issue-to-pr-cli/SKILL.md) |

ほかは、この場所で動かす。

移行前は `tools/` にあった（AI-tools から履歴を移さずにコピー）。ディレクトリの構成と深さは `tools/` の時と同じ。

### AI コーディングツールの CLI ラッパー

- [agentflow](agentflow/AGENTS.md)（旧 wrapper） — Claude / Codex / Cursor / Copilot（SDK・CLI）/ Cline / Antigravity CLI（`agy`）を設定で切り替えて呼ぶコア。ライブラリだけで、コマンドは持たない
- [agentflow-workflows](agentflow-workflows/AGENTS.md) — agentflow を使うワークフロー（1 回の問い合わせ、TODO 駆動の反復ランナー 2 つ、プランの作成から完了まで、自動リファクタ）と、起動するコマンド。反復ランナーに自分のコードを直させて改善点を集めるドッグフーディング（スキル `agentflow-dogfood`、`agentflow-workflows/dogfood/`）付き
  - 他のリポジトリで使う: `skill-tools tools install agentflow-workflows`（claude コアだけ。ほかのコアは extra を足して入れ直す）のあと、任意のリポジトリで `agentflow-workflows list` / `agentflow-workflows <workflow> ...`。設定は作業先の `.agentflow/config.toml` → `~/.config/agentflow/config.toml` → `agentflow-workflows/config.toml` の順に探し、`.env` は `~/.config/agentflow/.env` に置くのを勧める。手順は [「他のリポジトリで使う」](agentflow-workflows/AGENTS.md#他のリポジトリで使う)
  - `plan_runner`（プランの作成から完了まで）: `agentflow-workflows plan_runner "<依頼>"`、続きからは `--plan plans/<name>`。スキルとシェルを使うので、自分の作業ツリーで自分が起動するときだけ使う。説明は [使い分け](agentflow-workflows/docs/workflows.md#plan_runner--依頼からプランを作り完了まで進める)
  - `auto_refactor`（自動リファクタ）: アンブレラのコードの指定した場所を使い捨てのクローンでリファクタし、機械判定（ゲート）と独立レビューの両方を通ったものだけを採用する。アンブレラのルートで `just auto-refactor` から動かす（単体の clone では動かない）。コマンドは [README](agentflow-workflows/src/agentflow_workflows/auto_refactor/README.md)、使いどころと設計判断は [auto-refactor](../maintenance/docs/auto-refactor.md)、手順は [running-auto-refactor](../maintenance/plugin/skills/running-auto-refactor/SKILL.md) スキル
  - 使い方スキル: [`agentflow-cli`](_plugin/workflow-tools/skills/agentflow-cli/SKILL.md)（`skill-tools skills install agentflow-cli`）

### トリガーとアクション

`automation` は時刻や GitHub ISSUE などのトリガーで、設定したコマンドを共通ランナーで起動する。Windows タスクスケジューラ・macOS の LaunchAgent・Linux（WSL を含む）の systemd --user タイマーは `automation timer run` を起動し、時刻トリガーのジョブとして `automation issue poll` を周期的に起動する。poll は認可済みの ISSUE に対して route のコマンドを 1 回だけ起動する。見本の route は `issue-to-pr` を起動する。どのトリガーにも任意のコマンドをつなげられる。

```mermaid
flowchart LR
    OS["Windows タスク / macOS LaunchAgent / Linux systemd --user"] -->|"automation timer run"| Timer["timer トリガー"]
    Timer --> Runner["runner（共通の実行）"]
    Runner --> Any["任意のコマンド"]
    Runner -->|"automation issue poll"| Issue["github_issue トリガー"]
    Issue --> Runner2["runner（共通の実行）"]
    Runner2 -->|"issue-to-pr"| PR["issue-to-pr アクション"]
    Runner2 --> Any2["任意のコマンド"]
    PR --> Docker["claude-docker"]
```

- [automation](automation/README.md) — 時刻トリガー（Windows タスクスケジューラ・macOS LaunchAgent・Linux（WSL）の systemd --user タイマーへの同期と実行）と GitHub ISSUE トリガー（ラベルの検知・認可・試行記録）、両者が使う共通ランナー。旧 `schedule/` からの移行手順と、macOS・Windows・Linux（WSL）の確認項目を含む
  - 他のリポジトリで使う: `skill-tools tools install automation` のあと、`automation init`。手順は [「別のリポジトリで使う」](automation/README.md#別のリポジトリで使う)
  - 使い方スキル: [`automation-cli`](_plugin/workflow-tools/skills/automation-cli/SKILL.md)（`skill-tools skills install automation-cli`）
- [issue-to-pr](issue-to-pr/README.md) — 認可済みの ISSUE 1 件を PR にする Docker worker。ISSUE の監視は持たず、automation の route から起動される
  - 他のリポジトリで使う: `skill-tools tools install issue-to-pr` と `skill-tools tools install claude-docker`。手順は [「別のリポジトリで使う」](issue-to-pr/README.md#別のリポジトリで使う)
  - 使い方スキル: [`issue-to-pr-cli`](_plugin/workflow-tools/skills/issue-to-pr-cli/SKILL.md)（`skill-tools skills install issue-to-pr-cli`）
- [claude-docker](claude-docker/README.md) — Git スナップショットを使い捨て Docker コンテナに渡し、Claude の実行結果と差分を返す

定期実行や ISSUE 処理の設定は、各パッケージのフォルダに置く（`config.toml`・`.env`・`config/*.yaml` は gitignore 済み。Git には `*.example.*` だけを置く）。新しいフォルダを足したら、そのフォルダに `AGENTS.md` と `CLAUDE.md` を置き、この一覧に追記する。

### ブラウザテストの生成

- [playwright-app](playwright-app/AGENTS.md) — 自然言語のテストストーリーを AI が `playwright-cli` で実行し、再実行可能な Playwright テスト（`.spec.ts`）を生成する（Playwright 研究用クローンから移設）

### サイトの評価

- [site-review](site-review/README.md) — サイトを巡回して、画面つきの地図を 1 枚の HTML にする（`map`。課金なし）。続けて、移動の直感性とデザインを AI で評価してレポートにする（`run`。課金あり）。繰り返し使うと指摘が台帳に溜まり、前回との差が出る。ログインが要るサイトにも対応する
  - 他のリポジトリで使う: `skill-tools tools install site-review` のあと、任意のフォルダで `site-review map <URL>`。手順は [「別のリポジトリで使う」](site-review/README.md#別のリポジトリで使う)
  - 使い方スキル: [`site-review-cli`](_plugin/workflow-tools/skills/site-review-cli/SKILL.md)（`skill-tools skills install site-review-cli`）
