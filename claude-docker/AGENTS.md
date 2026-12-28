# Claude Docker

[README.md](README.md) にイメージの作成、設定例、手動実行、検証の入口を記載する。

- `claude_docker.runner.run()` は CLI と ISSUE worker が共有するホスト側の入口。Git のスナップショット、実行上限、終了コード・ログ・パッチを扱う。
- Claude Agent SDK は `container.py` がイメージ内で読み込む。Docker は `--network=none` とし、`api_relay.py` の固定 TLS 接続経由で Anthropic API を呼ぶ。
- `managed-settings.json` と SDK オプションでファイル操作ツールを限定する。Git の設定、秘密、ソケットをホストからマウントしない。変更を適用する呼び出し側はパッチの対象と内容を検証する。
- 設定と `.env` の場所は `paths.py` の `Places` が決め、`issue-to-pr` も名前を渡して使う（順番は [README](README.md#設定の場所)）。変えるときは `issue-to-pr/tests` も流す。作業先のフォルダは候補に入れない。他人も書けるリポジトリでありうるため。
- ISSUE worker はモデルと実行上限を直接渡し、設定ファイルは使わない。API キーだけは `api_key` が、呼び出し側の `.env` のあとに claude-docker の `.env` も探す。
- 最初の引数が `init`・`build` のときだけ別のコマンドになる。ほかは `claude-docker --source …` の書式のまま受ける。
- 隔離・実行の変更は `CLAUDE_DOCKER_TEST=1` でも検証する。テストは GitHub や Anthropic の本番操作を伴わない。
