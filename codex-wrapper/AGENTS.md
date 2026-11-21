# Codex SDK 最小ラッパー

Python の公式 Codex SDK (`openai-codex`) で、読み取り専用スレッドに1ターン問い合わせる。
Python 3.11 以降が必要。SDK の動作確認対象は 0.169.0（2026-11-14 時点）。

## セットアップ・実行

`codex login` で認証し、リポジトリルートから実行する。

```sh
cp workflow/codex-wrapper/config.example.toml workflow/codex-wrapper/config.toml
uv run --no-project --with openai-codex python workflow/codex-wrapper/main.py "1+1="
uv run --no-project --with openai-codex python workflow/codex-wrapper/main.py --model standard "1+1="
```

モデルと上限の設定項目は `config.example.toml` を参照。`--model` はカタログのエイリアスを指定し、省略時は `models.default` を使う。実行結果のモデル・スレッド ID・使用量・終了理由は `logs/agent.jsonl` に保存する。トークンと item の上限は通知単位なので超過する場合がある。タイムアウトはターン開始後の監視時間で、スレッド・ターンの作成時間は含まない。USD のコストは SDK から取得できない。

テスト（実 API は呼ばない）:

```sh
cd workflow/codex-wrapper
uv run --no-project python -m unittest test_codex_config test_monitor
```

## 関連ファイル

- `skills/plugins/ai-tools-knowledge/skills/codex-sdk-use/SKILL.md`
