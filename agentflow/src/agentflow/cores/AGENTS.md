# cores/ — SDK ごとのコア

各フォルダが 1 つの SDK を包み、`common.interface.Core` を継承したクラスのインスタンスを `CORE` として公開する。SDK は `run()` の中で遅延 import する（SDK 未導入でも設定の読み込みとテストが通るように）。

## コア一覧

| コア                                 | 包むもの                         | 依存            | 確認の状態                                 |
| ------------------------------------ | -------------------------------- | --------------- | ------------------------------------------ |
| [claude](claude/AGENTS.md)           | Claude Agent SDK                 | extra `claude`  | 実 API（2026-11-25）                       |
| [codex](codex/AGENTS.md)             | Codex SDK                        | extra `codex`   | 実 API（2026-11-25、openai-codex 0.172.0） |
| [cursor](cursor/AGENTS.md)           | Cursor SDK                       | extra `cursor`  | SDK スタブのみ。実 API は未確認            |
| [copilot](copilot/AGENTS.md)         | GitHub Copilot SDK               | extra `copilot` | SDK スタブのみ。実 API は未確認            |
| [copilot_cli](copilot_cli/AGENTS.md) | `copilot` コマンド（子プロセス） | CLI             | 実 API（2026-12-04、CLI 1.0.119）          |
| [cline](cline/AGENTS.md)             | Cline SDK（Node のブリッジ経由） | pnpm            | 実 API（2026-11-26）                       |
| [agy](agy/AGENTS.md)                 | `agy` コマンド（子プロセス）     | CLI             | 実 CLI（2026-12-27、macOS）                |

「実 API」「実 CLI」は、3 ワークフローと `todo.json` の保護を確かめたもの。claude 以外は Claude との混在も含む。各コアの挙動（権限・保護・上限・認証）と確認の詳細は各フォルダの AGENTS.md。日付付きの確認記録は当時のモデル ID のまま残す（書き換えると事実と食い違う）。

実 API での確かめ方（課金あり）。最後の混在では、`allowed_models` に両方のエイリアスを入れる:

```sh
agentflow-workflows minimal_agent --model <エイリアス>
agentflow-workflows todo_runner "俳句を3つ作り、haiku1.txt、haiku2.txt、haiku3.txt に1句ずつ書く" --workdir "$(mktemp -d)" --model <エイリアス>
agentflow-workflows todo_detail_runner "hello.txt に hello と書くタスクを1件作る。detail は false、model は <エイリアス>" --workdir "$(mktemp -d)"
```

## 契約

セッション ID が分かったコアは `request.emit("session", "", session_id=...)` で通知する。ID が変われば再通知し、共通層はタイムアウト時にも最後の ID を記録する。

進捗のイベントで守ること（種類の一覧は `AgentEvent` の docstring）:

- `tool`: ツールの入力を加工せずに `input=` で渡す。1 行の短い要約にするのは共通層。差分の本文のように対象を表さない大きな中身しか無いときは、パスなどの対象だけを渡す
- `tool_result`: ツール名と、`output=`（結果を 1 つの文字列にしたもの）・`is_error=` を渡す。結果が空でも流す。文字列にするのはコア（文字の部分をつなぎ、画像などは `[image]` のような種類名に置き換え、構造しか無い結果は JSON にする。部品は [`tool_output.py`](../common/tool_output.py)）、短い 1 行に縮めるのは共通層
- `result`: `status=` に、返す `AgentResult.status` と同じ値を付ける
- `final`（最後の応答）: コアは流さない。共通層が `AgentResult.text` から流す

質問ツール（`request.ask`。仕様は [`common/docs/ask.md`](../common/docs/ask.md)）に対応するコアは `capabilities.ask = True` にし、次を守る。今は claude・codex だけで（実 API で `--ask` の通しを確認、2026-12-28。結果は各フォルダ）、ほかのコアに渡すと `run_agent()` が `ValueError` にする。

- 渡された stdio の MCP サーバーをそのまま起動させ、ツールの呼び出しを `ask.timeout_seconds` まで待つ設定にする（SDK の既定の上限は、質問の期限より短いことがある）
- 許可するのは質問ツールだけにし、ほかのツールの権限や承認の方針は変えない
- 待っている間に、モデルが動いたりコアの上限を消費したりしないことを実 API で確かめる

権限 `full`（`access="full"`。普段そのマシンで使うのと同じ道具と設定）に対応するコアは `capabilities.full_access = True` にし、次を守る。今は claude だけで、ほかのコアに渡すと `run_agent()` が `ValueError` にする。

- スキル、シェル、サブエージェント、Web と、利用者とプロジェクトの設定（指示のファイルとフック）を使わせる
- 確認待ちで止まらせず、許可していないものは拒否する。確認をすべて飛ばすモードは使わない
- `git push`・`--no-verify`・`gh` の書き込みと `request.denied_commands` を、サブエージェントの分も含めて拒否する。語で判定し、引用符の中の文字列では止めない
- 質問は `request.ask` のツールに一本化し、コア自身の質問ツールは渡さない
- 守れないこと（シェルからの保護ファイルの読み書きなど）を、コアの AGENTS.md に書く

構造化した答え（`request.answer_schema`）に対応するコアは `capabilities.answer_schema = True` にし、形に合うものだけを `AgentResult.answer` に入れる。得られなければ `answer_error` に理由を入れ、それだけを理由に `status` を `failed` にしない。聞き直すかは使う側が決める。今は claude だけ。

コアが守ること（parse_* の戻り値と検証、run() の権限・保護・上限・キャンセル・結果）は [`common/interface.py`](../common/interface.py) の `Core` の docstring が正。3 段で破れを検出する。

| いつ                      | 何を                                                                                                                                                                                                  | どこで                                           |
| ------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------ |
| クラス定義時（import 時） | 契約メソッドの引数名・種類、`run` が `async def` か                                                                                                                                                   | `Core.__init_subclass__`                         |
| インスタンス化・登録時    | 抽象メソッドの実装漏れ、`Core` の継承、`name`（登録名と一致）、`capabilities` の型                                                                                                                    | ABC、`check_core()`（`Registry` が呼ぶ）         |
| テスト                    | 未知キーの拒否、上限の必須、limits の型、SDK 無しでの import と extra 名（Node コアは `pnpm install`、CLI コアはインストール方法）入りのエラー、`missing_dependency()` の結果、登録表とフォルダの一致 | [`test_core_contract.py`](test_core_contract.py) |

依存の種類ごとの決まり（契約テストの区分のどれか 1 つに入れる）:

| 依存                    | コア                           | コアに書くこと                                                                                                                                           | 契約テスト                                  |
| ----------------------- | ------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------- |
| Python の SDK（extra）  | claude・codex・cursor・copilot | クラス属性 `sdk_module`（`run()` で import するトップレベル名。`find_spec` に渡すので import 文と同じ名前）と `sdk_extra`（extra 名）                    | `SDK_MODULES`（属性から作る）               |
| Node のブリッジ（pnpm） | cline                          | `cores/<name>/bridge/` をアンブレラの `pnpm-workspace.yaml` に登録し、`run()` で子プロセスとして起動。依存が無いときのエラーに `pnpm install` を入れる   | `NODE_BRIDGES`                              |
| 手元の CLI              | copilot_cli・agy               | 場所を `[cores.<name>] command` で変えられるようにする。`shutil.which` は `run()` の中だけで呼び、無ければインストール方法を添えた `RuntimeError` にする | `CLI_BINARIES`（コア名 → 既定のバイナリ名） |

- extra のコアは、`Core.missing_dependency()` を使って使う側が起動時に（`agentflow-workflows` なら `command.py` の `check_core_dependencies`）欠けた extra を再インストールのコマンド付きで知らせる。ほかの 2 種類は `sdk_module` / `sdk_extra` を `None` のままにし、`run()` の中で確かめる
- CLI のコアは [`common/process.py`](../common/process.py) で新しいプロセスグループとして起動し、終わるときは最後に `kill_group()` を呼んで子孫を残さない（copilot_cli が呼ぶのは上限・キャンセルのときだけで、正常終了では呼ばない。Windows で止まるのは直接の子だけ。cline の Node のブリッジは対象外）
- CLI のコアのテストは偽の CLI のスクリプトを `command` に指定し、本物の CLI を起動しない
- 1 回の費用の上限（USD）で必ず止まり、かかった額を `cost_usd` で返すコアは、`call_cost_cap()` でその上限を返す。使う側は、これが分からないコアでは実行全体の費用の上限（`--max-total-cost-usd`・`auto_refactor`）を断る。今返すのは claude だけ。cursor などには 1 回の費用の上限が無く、cline は上限（`max_cost_usd`）があっても、額が分からないときに 0 を返すので当てにできない
- `provider` が必須のコアは `requires_provider = True` にする（設定の読み込みで止まる）

型引数（`Core[Config, Provider, Limits, Options]`）は parse_* の戻り値の型で、同じ値が `AgentRequest[...]` の同名フィールドで run() に届く。プロバイダに対応しないコアは Provider を `NoReturn` にし、parse_provider で `checker.fail` する。

## フォルダの中身（共通）

- `__init__.py` — `CORE` を再公開する
- `core.py` — 本体。`Core` を継承し、`parse_config` / `parse_provider` / `parse_limits` / `parse_options` と `run()` を実装する
- `test_<name>_core.py` — SDK をスタブして実 API を呼ばない単体テスト（コア固有の挙動。共通の契約は `test_core_contract.py`）

## コアを足す手順

1. `cores/<name>/core.py` に `Core[Config, Provider, Limits, Options]` を継承したクラスを書き、`__init__.py` で `CORE` を公開する。`capabilities` は SDK の能力に合わせる
2. `common/registry.py` の `CORE_MODULES` と、`test_core_contract.py` の依存の区分（上の表）に足す
3. SDK を `pyproject.toml` の extra に足す（Node・CLI のコアは上の表のとおり）
4. `core_views.py` に、セッションの全文の開き方（`TRANSCRIPT_CORES`）と、`CORE_VIEWS`（使用量の単位と上限のキー・トークンの内訳の式・ツールの失敗のキー）を足す（漏れは `test_runs.py` が検出する）
5. [`config.example.toml`](../../../../agentflow-workflows/config.example.toml) のコメント（`limits.<core>` のキーなど）、上のコア一覧、[`agentflow-workflows/AGENTS.md` のコアごとの準備](../../../../agentflow-workflows/AGENTS.md#コアごとの準備)を更新し、フォルダに `AGENTS.md`（挙動・確認記録）と `CLAUDE.md` を置く

## テスト

アンブレラのルートで `uv run pytest workflow/agentflow/src/agentflow/cores`（1 つだけなら `workflow/agentflow/src/agentflow/cores/<name>`）。
