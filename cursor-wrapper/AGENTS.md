# Cursor SDK wrapper

## 概要

`main.py` は、Cursor Python SDK (`cursor-sdk`) を使った **2フェーズのマルチエージェント実行** ラッパーです。

- **フェーズ1（プランナー）**: ユーザーの目標を受け取り、タスク遂行に必要なサブエージェント（モデル・システムプロンプトなど）と実行計画（引き継ぎプロンプト）を設計する。サブエージェントの定義は、モデル出力のパースではなく **カスタムツール実行** で Python 側の状態に登録する（`register_subagent` / `set_handoff_prompt`）。これにより定義はスキーマ検証され、出力フォーマットの揺れに強くなる。
- **フェーズ2（実行）**: フェーズ1で登録されたサブエージェントを inline の `AgentDefinition` として紐づけた **新しいエージェント** を作成し、引き継ぎプロンプトを送って実行する。実行エージェントは必要に応じて `Agent` ツール経由でサブエージェントを起動する。

モデルと各 run の上限は `config.toml` で指定する。`cursor-sdk-bridge` を起動し `CursorClient` で接続する。`CURSOR_API_KEY` は `.env` または環境変数から読み、環境変数を優先する。プランナーのサブエージェント用モデルは例外としてカタログ外も含め SDK の利用可能モデル一覧から選ぶ。

`cp workflow/cursor-wrapper/config.example.toml workflow/cursor-wrapper/config.toml` で設定を作成する。`--model` → `CURSOR_MODEL` → `models.default` の順でエイリアスを選ぶ。旧 `.env` の `CURSOR_MODEL=grok-4.5-medium` のような実 ID は、カタログに対応するエイリアス（見本では `grok`）へ変更する。variant は `models.<alias>.variant` に SDK のパラメータを指定する。実行ごとの上限・モデル・使用量・終了理由は `logs/agent.jsonl` に記録し、USD は取得できた場合のみ記録する。上限はターン終了時の使用量に基づくため超過する場合がある。

## SDKの使い方

SDKのAPI・実践パターンは `skills/plugins/ai-tools-knowledge/skills/cursor-sdk-use/SKILL.md`（同梱の `custom-tools.md` / `subagents.md`）を確認すること。実装前に公式ドキュメント（`cursor-docs` スキル）で最新を確認する。

## 実行

cursor-sdk はルートの uv workspace メンバー（`workflow/cursor-wrapper`）としてインストール済み。`CURSOR_API_KEY` は `workflow/cursor-wrapper/.env` から読み込む。

```powershell
uv run python workflow/cursor-wrapper/main.py
uv run python workflow/cursor-wrapper/main.py "このリポジトリの目的を1文で説明し、補強用のサンプルコードを1つ示してください"
uv run python workflow/cursor-wrapper/main.py "..." --model grok
```

初回は `uv sync` で依存（`cursor-sdk`）を共有 venvへ解決すること。

## 関連ファイル

コードの編集・作成・デバッグ時は必ず以下のファイルを参照してください。

- `skills/plugins/ai-tools-knowledge/skills/cursor-sdk-use/`
  - Cursor SDK のドキュメントを Markdown 形式でまとめたものです。特に `custom-tools.md`（カスタムツール）と `subagents.md`（サブエージェント / `AgentDefinition`）を参照してください。
