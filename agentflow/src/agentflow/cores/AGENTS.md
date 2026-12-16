# cores/ — SDK ごとのコア

各フォルダが 1 つの SDK を包み、`common.interface.Core` を継承したクラスのインスタンスを `CORE` として公開する。SDK は `run()` の中で遅延 import する（SDK 未導入でも設定の読み込みとテストが通るように）。

| コア                                 | SDK                                                                     |
| ------------------------------------ | ----------------------------------------------------------------------- |
| [claude](claude/AGENTS.md)           | Claude Agent SDK                                                        |
| [codex](codex/AGENTS.md)             | Codex SDK                                                               |
| [cursor](cursor/AGENTS.md)           | Cursor SDK                                                              |
| [copilot](copilot/AGENTS.md)         | GitHub Copilot SDK                                                      |
| [copilot_cli](copilot_cli/AGENTS.md) | GitHub Copilot CLI（SDK ではなく `copilot` コマンドを子プロセスで起動） |
| [cline](cline/AGENTS.md)             | Cline SDK（Node。ブリッジ経由）                                         |
| [agy](agy/AGENTS.md)                 | Antigravity CLI（`agy` コマンドを子プロセスで起動）                     |

各コアの挙動（権限・保護・上限・認証）と確認状況は [`../AGENTS.md` のコア一覧](../../../AGENTS.md#コア一覧)、コアを足す手順は [同・コアを足す手順](../../../AGENTS.md#コアを足す手順)。

## 契約

セッション ID が分かったコアは `request.emit("session", "", session_id=...)` で通知する。ID が変われば再通知し、共通層はタイムアウト時にも最後の ID を記録する。

コアが守ること（parse_* の戻り値と検証、run() の権限・保護・上限・キャンセル・結果）は [`common/interface.py`](../common/interface.py) の `Core` の docstring が正。3 段で破れを検出する。

| いつ                      | 何を                                                                                                                                                                                                  | どこで                                           |
| ------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------ |
| クラス定義時（import 時） | 契約メソッドの引数名・種類、`run` が `async def` か                                                                                                                                                   | `Core.__init_subclass__`                         |
| インスタンス化・登録時    | 抽象メソッドの実装漏れ、`Core` の継承、`name`（登録名と一致）、`capabilities` の型                                                                                                                    | ABC、`check_core()`（`Registry` が呼ぶ）         |
| テスト                    | 未知キーの拒否、上限の必須、limits の型、SDK 無しでの import と extra 名（Node コアは `pnpm install`、CLI コアはインストール方法）入りのエラー、`missing_dependency()` の結果、登録表とフォルダの一致 | [`test_core_contract.py`](test_core_contract.py) |

例外: SDK が Node 専用のコア（cline）は、SDK を遅延 import する代わりに `run()` の中で Node のブリッジを子プロセスとして起動する。依存は extra ではなく pnpm のパッケージ（`cores/<name>/bridge/`）で、契約テストは `NODE_BRIDGES` に載せて「依存が無いときのエラーに `pnpm install` が入る」ことを確かめる。

例外: 手元の CLI を包むコア（copilot_cli、agy）は、`run()` の中で CLI のバイナリ（`[cores.<name>] command` で場所を変えられる）を `shutil.which` で解決して子プロセスとして起動する。依存は extra でも pnpm でもなく、契約テストは `CLI_BINARIES` に載せて「バイナリが無いときのエラーにインストール方法が入る」ことを、PATH を空にして本物の CLI を起動せずに確かめる。単体テストは SDK のスタブの代わりに偽の CLI のスクリプトを使う。

Python の SDK を extra で入れるコア（claude・codex・cursor・copilot）は、クラス属性 `sdk_module`（`run()` で import する SDK のトップレベル名。`find_spec` に渡すので、`copilot` のような一般的な名前でも import 文と同じ名前にする）と `sdk_extra`（extra 名）を書く。`Core.missing_dependency()` がそれで SDK の有無を確かめ、ワークフローの起動時に共通層（`common/cli.py` の `check_core_dependencies`）が、使いうるコアの欠けた extra をまとめて再インストールのコマンド付きで知らせる。契約テストの `SDK_MODULES` はこの属性から作る。Node のブリッジ・CLI のバイナリを使うコアは両方 `None` のまま（依存は `run()` の中で確かめる）。

型引数（`Core[Config, Provider, Limits, Options]`）は parse_* の戻り値の型で、同じ値が `AgentRequest[...]` の同名フィールドで run() に届く。プロバイダに対応しないコアは Provider を `NoReturn` にし、parse_provider で `checker.fail` する。

## フォルダの中身（共通）

- `__init__.py` — `CORE` を再公開する
- `core.py` — 本体。`Core` を継承し、`parse_config` / `parse_provider` / `parse_limits` / `parse_options` と `run()` を実装する
- `test_<name>_core.py` — SDK をスタブして実 API を呼ばない単体テスト（コア固有の挙動。共通の契約は `test_core_contract.py`）

## テスト

アンブレラのルートで `uv run pytest workflow/agentflow/src/agentflow/cores`（1 つだけなら `workflow/agentflow/src/agentflow/cores/<name>`）。
