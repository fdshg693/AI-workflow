# workflow/

単なる CLI 利用を超えた、手元で組み替えて使うカスタマイズ可能なワークフローの置き場。AI コーディングツールの CLI ラッパー、サンドボックス、スケジュール実行などを置く。

`tools/` の配布 CLI と違い、ここに置くものは `registry/repo-tools.yaml`・`ai-tools.yaml` に登録せず、付属スキル（`_plugin`）も持たない。

## 規約

- [コーディング規約](docs/coding-conventions.md) — モデル・プロバイダは各ワークフローの `config.toml` で一元管理し、Git には `config.example.toml` だけを置く。ほか、上限値・権限・プロンプト・ログ・テストの書き方

## 中身

移行前は `tools/` にあった（AI-tools から履歴を移さずにコピー）。ディレクトリの構成と深さは `tools/` の時と同じ。

### AI コーディングツールの CLI ラッパー

- [wrapper](wrapper/AGENTS.md) — Claude / Codex / Cursor / Copilot / Cline を設定で切り替えられるワークフローと、TODO 駆動の反復ランナー

### エージェントの自動実行

Windows タスクスケジューラと macOS のログインユーザーの LaunchAgent は、`command` 形式のジョブで `ai-schedule run` を起動する。時刻ジョブと、`issue-agent` が認可した ISSUE のコマンドは共通ランナーで実行する。

```mermaid
flowchart LR
    Windows["Windows タスク"] --> Schedule["ai-schedule run"]
    Mac["macOS LaunchAgent"] --> Schedule
    Schedule --> Runner["共通コマンドランナー"]
    Runner --> Command["時刻ジョブのコマンド"]
    Runner -->|監視ジョブ| Monitor["issue-agent の監視・認可"]
    Monitor -->|認可済み ISSUE| Runner
    Runner --> Handler["設定した ISSUE コマンド"]
    Runner --> Worker["既定の ISSUE worker"]
    Worker --> Docker["Claude Docker"]
    Manual["手動 CLI"] --> Docker
```

- [claude-docker](claude-docker/README.md) — Git スナップショットを使い捨て Docker コンテナに渡し、Claude の実行結果と差分を返す
- [sandbox](sandbox/README.md) — GitHub ISSUE のラベルを検知し、Docker の使い捨てコンテナでエージェントを動かす
- [schedule/ai-schedule](schedule/ai-schedule/README.md) — Windows タスクと macOS LaunchAgent の同期、時刻ジョブの実行、旧 PowerShell ジョブの移行
- [schedule/issue-agent](schedule/issue-agent/README.md) — ISSUE コマンドの設定、Docker worker、試行履歴を保持した切替と復旧

### ブラウザテストの生成

- [playwright-app](playwright-app/AGENTS.md) — 自然言語のテストストーリーを AI が `playwright-cli` で実行し、再実行可能な Playwright テスト（`.spec.ts`）を生成する（Playwright 研究用クローンから移設）
