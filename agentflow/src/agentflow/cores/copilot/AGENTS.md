# cores/copilot — GitHub Copilot SDK のコア

GitHub Copilot SDK を包み、`CORE` を公開する。コア共通の約束・確認の状態・実 API での確かめ方は [`cores/`](../AGENTS.md)。

## ファイル

- `core.py` — 本体（設定の検証と `run()`。SDK は `run()` 内で遅延 import）
- `test_copilot_core.py` — SDK をスタブした単体テスト
- `__init__.py` — `CORE` の再公開

## 挙動

- GitHub Copilot の認証は `COPILOT_GITHUB_TOKEN` → `GH_TOKEN` → `GITHUB_TOKEN` → Copilot CLI のログインの順に選ぶ。ログインの可否は `use_logged_in_user` で設定する。BYOK はエイリアスの `provider` と、そのプロバイダの `api_key_env` で指定する。
- シェルを除外し、保護パスへのアクセスを PreToolUse フックで拒否する（`protection = pre-deny`）。権限コールバックは作業ディレクトリ内への書き込みのみ許可し、読み取り専用の場合は書き込みを拒否する。
- ターン開始の通知数と usage 通知の累計トークンを監視し、セッションの中断 API で上限を適用する。
- 発話は、断片（`assistant.message_delta`）を溜めて、応答が完成したとき（`assistant.message`）に 1 件で流す。上限・エラー・タイムアウトで止まったときは、溜めた途中までの本文を、終了の通知や中断の要求より前に 1 回だけ流す
- CLI は初回実行時に SDK が GitHub Releases から取得する。事前に取るなら `uv run --package agentflow-workflows --extra copilot --locked python -m copilot download-runtime`、既存のバイナリを使うなら `COPILOT_CLI_PATH` で指定する

## 変更するとき

- 挙動を変えたら「挙動」の節と[コア一覧](../AGENTS.md)の状態を更新する
- 設定キー（`limits.copilot` / `options.copilot` など）を変えたら `agentflow-workflows/config.example.toml` のコメントも更新する
- SDK は extra `copilot` で入る（アンブレラのルートで `uv sync --package <使う側のパッケージ> --extra copilot`）

## テスト

アンブレラのルートで `uv run pytest workflow/agentflow/src/agentflow/cores/copilot`（実 API は呼ばない）。
