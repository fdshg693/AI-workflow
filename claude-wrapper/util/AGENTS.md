# util — claude-wrapper 共通ヘルパー

`config.py` は `../config.toml` のカタログと上限を読み込み検証する。設定キーの説明は [`../config.example.toml`](../config.example.toml) のコメントが正。各スクリプトは `from util.config import load_config` を使う。`agent_run.py` は SDK 呼び出し・タイムアウト・JSON ログを共通化する。

テスト: `uv run --project workflow/claude-wrapper python -m unittest discover -s workflow/claude-wrapper/util`（リポジトリルートから）。
