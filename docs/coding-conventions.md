---
type: Repo Convention
title: workflow/ のコーディング規約
description: "Coding conventions for the workflow/ submodule, where almost everything drives AI agents: models, providers and other non-secret run settings live in one config file per workflow (config.toml), only config.example.toml is committed and the real file is gitignored; secrets stay in .env with a committed .env.example; code refers to models by catalog alias and never hard-codes model ids; plus rules for fail-fast config validation, runaway limits (turns, timeouts, cost), least-privilege permissions, prompt placement, structured output, logging, state, and tests that never hit real APIs. Use when adding or changing a workflow under workflow/, adding a model or provider, or reviewing code here."
tags: [workflow, conventions, config]
generated: { by: claude-code/claude-opus-5-5, at: 2026-11-20T02:42:08Z }
status: draft
---

# workflow/ のコーディング規約

`workflow/` のコードはほぼすべて AI エージェントを動かす。モデルの世代交代、プロバイダの切り替え、API キーの管理、暴走やコストの抑止が繰り返し問題になるので、それをコードの書き方で防ぐための規約をまとめる。

設定の読み込み順・`.env` の扱いなど、アンブレラ全体の共通ルールは [tool-conventions](../_umbrella/maintenance-docs/tool-conventions.md) に従う。この文書はその上に `workflow/` 固有のルールを足す。食い違うときはこの文書を優先する。

## 1. 設定ファイルでモデル・プロバイダを一元管理する

### 規則

1. **ワークフローごとに設定ファイルを 1 つ持つ。** 名前は `config.toml`。置き場所は uv / pnpm プロジェクトのディレクトリ直下、プロジェクトが無ければエントリスクリプトのあるディレクトリ直下（例: `issue-to-pr/config.toml`、`agentflow-workflows/config.toml`）。例外は `automation` で、次の注記を参照。他のリポジトリから使うものは、clone の外の設定を先に探す（次の「clone の外の設定」）。
2. **Git 管理するのは見本の `config.example.toml` だけ。** 実ファイル `config.toml` は gitignore する（ルートの [`.gitignore`](../.gitignore) で一括指定済み）。見本はそのまま `cp` すれば動く値で埋め、各キーにコメントで意味・選べる値・既定値を書く。
3. **モデル ID・プロバイダ・エンドポイントはコードに直書きしない。** `MODEL = "gpt-..."` のような定数や、`os.environ.get("X_MODEL", "sonnet")` のフォールバック値も直書きに当たる。値は `config.toml` にだけ書き、コードは設定から受け取る。
4. **コードやラベル・TODO ファイルからは、カタログのエイリアスで指す。** 実 ID（`claude-opus-5-6` など）への対応は設定ファイルの `[models.<alias>]` に書く。モデルを差し替えるときは設定ファイル 1 か所を直せば済むようにする。
5. **既定モデルは設定ファイルの `default` で決める。** コード側に既定モデルを持たない。
6. **秘密情報は設定ファイルに書かない。** API キー・トークン・秘密鍵のパスは `.env`（見本は `.env.example`）か環境変数から読む。`config.toml` に秘密情報らしきキー（`*_key`、`*_token`、`*_secret`）があれば読み込み時にエラーで止める。
7. **`config.toml` が無いときは、黙って見本を読まずにエラーで止める。** メッセージには探したパスと、作り方（`cp config.example.toml config.toml`。`init` があるものは `init`）を出す。

**例外（automation）:** `automation` はモデルを扱わないため、設定を YAML にする（`config/timer.yaml`・`config/github-issue.yaml`、見本はそれぞれ `*.example.yaml`）。モデルを扱う `issue-to-pr` だけが `config.toml` を使う。設定は自動で探さず、必ずパスで受け取る。`timer sync` は YAML に無い登録を消すので、違う YAML を拾うと動いているジョブが消えるため。

Cursor のプランナーが子エージェント用に選ぶモデルは、SDK の利用可能モデル一覧から選ぶためカタログ外も許容する。

### clone の外の設定

他のリポジトリから使うもの（`agentflow-workflows`・`site-review`・`claude-docker`・`issue-to-pr`）は、次のようにする。

- 探す順は、`--config` → 環境変数 → 作業先の Git ルートの `.<名前>/` → `~/.config/<名前>/`（`XDG_CONFIG_HOME` に従う）→ clone の中。最初に見つかった 1 つを使う。
- **他人が書けるリポジトリを対象にするもの（`claude-docker`・`issue-to-pr`）は、作業先の設定と `.env` を読まない。** コミットされた設定で、任意のコマンドが動いたり、費用の上限が変わったりするため。
- 新しく作るものは、使った設定の場所を起動時に標準エラーへ 1 行出し、見本を写す `init` を持つ。`init` は、既にあれば上書きせずに止まり、秘密情報を書かず、ほかの設定との優先順位が変わるときは知らせる。
- 作業先に作るフォルダには、中身が `*` の `.gitignore` を置く。作業先の `.gitignore` は触らない。

`agentflow-workflows` の詳しい順は [agentflow の設定とログの場所](../agentflow/src/agentflow/common/AGENTS.md#設定とログの場所)、`site-review` は [README](../site-review/README.md#設定の場所)。

### 設定の分け方

| 置き場所             | 書くもの                                                                               | Git                           |
| -------------------- | -------------------------------------------------------------------------------------- | ----------------------------- |
| `config.toml`        | モデルカタログ・既定モデル・プロバイダ・ベース URL・上限値（ターン数・タイムアウト等） | 無視（見本だけ管理）          |
| `.env`               | API キー・トークンなど秘密情報だけ                                                     | 無視（`.env.example` を管理） |
| 環境変数・CLI フラグ | 一時的な上書き                                                                         | ―                             |

解決順は **CLI フラグ → 環境変数 → `config.toml`**。上書き用の環境変数の空文字は未設定とみなす（tool-conventions の規則 1 の例外）。コード内の既定値は、モデル以外の上限値（タイムアウト等）に限って持ってよい。

### 見本の形

```toml
# config.example.toml — cp config.example.toml config.toml して使う。
# config.toml は gitignore 済み。秘密情報はここに書かず .env へ。

[models]
default = "standard"          # 下の [models.<alias>] のどれか

[models.fast]
provider = "anthropic"
id = "claude-haiku-5-5"
note = "要約・分類など軽い処理"

[models.standard]
provider = "anthropic"
id = "claude-sonnet-5-6"
note = "通常のコーディングタスク"

[models.deep]
provider = "anthropic"
id = "claude-opus-5-6"
note = "設計・難しいデバッグ。コスト高"

[providers.anthropic]
api_key_env = "ANTHROPIC_API_KEY"   # キー本体ではなく、読む環境変数名を書く

[limits]
max_turns = 30
timeout_seconds = 1800
max_budget_usd = 5.0
```

- `provider` は `[providers.<name>]` のどれかを指す。ベース URL・API の種類（`wire_api` 等）・キーを読む環境変数名はプロバイダ側に書く。
- 実 ID がアカウントや時期で変わるもの（SDK の `models.list()` で解決するもの等）は、カタログに要求する ID を書き、実際に解決した ID はログに残す（後述）。

### 実装の目安

- 設定の読み込みはワークフローごとに 1 モジュール（`config.py` / `lib/config.mjs`）にまとめ、型付きのオブジェクト（`dataclass` 等）を返す。ほかのモジュールは環境変数や TOML を直接読まない。
- Python は標準の `tomllib`、Node は `smol-toml` を使う。
- 複数のスクリプトが同じカタログを使うなら、ワークフロー内で 1 ファイルを共有する（例: `agentflow-workflows/` 配下は [`agentflow-workflows/config.toml`](../agentflow-workflows/config.example.toml) を共有する）。複数エージェントを扱う agentflow では、各 `[models.<alias>]` の `core` で使うコアを選ぶ。

## 2. 設定は起動時に検証して早く落とす

- 未知のキー、型違い、カタログに無いエイリアス、`default` の指し先が無い、を読み込み時にエラーにする。エラーには設定ファイルの絶対パスとキー名を入れる。
- 必須の環境変数が無いときは、探した場所（環境変数名・`.env` の絶対パス）を出す（[tool-conventions](../_umbrella/maintenance-docs/tool-conventions.md) の規則 5）。
- `agentflow/` の共通ローダは共有の構造を検証する。`[cores.<name>]`、プロバイダ、コンポーネントの `options.<core>` と `limits.<core>` の内容は対応するコアが検証する。
- エージェントが返したモデル指定（TODO の `model` 等）も、使う前にカタログで検証する。

## 3. 暴走とコストに上限を付ける

- エージェントを呼ぶ箇所には必ず **ターン数・タイムアウト** の上限を付ける。SDK が対応していれば **予算（USD・トークン）** の上限も付ける。値は `config.toml` の `[limits]` から読む。agentflow ではコンポーネントごとに `limits.timeout_seconds` と `limits.<core>` を設定する。
- SDK に上限がない場合は呼び出し側でイベントや時間を監視し、SDK の中断 API で止める。通知を待つため 1 ターン分などの超過はありうる。
- USD の上限は実行中にコストを取得できる場合に付け、取得できない場合はトークン上限で代える。
- ループ・定期実行するものは、1 サイクルで処理する件数の上限を持つ（`max_issues_per_cycle` 等）。
- 同じ入力を何度も処理しないよう、試行の記録を持つ（`automation` の ISSUE トリガーの試行記録と同じ考え方）。

## 4. 権限は最小にする

- ツール許可は allowlist で明示する。`bypassPermissions` やそれに相当するモードは、使い捨てコンテナや専用 worktree の中でだけ使う。
- 書き込み可能な範囲（作業ディレクトリ）を明示し、ホームディレクトリやリポジトリ全体を渡さない。
  - 例外: 使い捨ての dogfood worktree（[agentflow のドッグフーディング](../agentflow-workflows/dogfood/README.md)）は、そのルートごと作業ディレクトリに渡してよい。メインのチェックアウトとは別で、変更は `dogfood/` ブランチのコミットとして残り、取り込むまで捨てられる。
  - 例外: agentflow の権限 `full`（シェル・スキル・利用者の設定を渡す。[claude コアの説明](../agentflow/src/agentflow/cores/claude/AGENTS.md#full普段の-claude-code-と同じ道具と設定)）は、作業ツリーの外にも書ける。使ってよいのは、ユーザーが自分で起動し、本人の作業ツリーで動く実行だけ。ISSUE など外部の入力で起動するものや、定期実行では使わない。使うかどうかはワークフローのコードで決め、設定やコマンドラインからは広げられないようにする。
- アプリが管理するファイル（`todo.json` 等）をエージェントに直接書かせない。結果は決まった形で返させ、アプリが検証してから書く。
- 外部から来る入力（ISSUE 本文・コメント）でエージェントを起動するときは、実行してよい投稿者を制限する。

## 5. プロンプトはコードから分ける

- プロンプト本文はロジックに埋め込まず、`prompts.py` か `prompts/*.md` にまとめる。差し込む値はテンプレート変数にする。
- プロンプトにモデル ID を書かない。モデル一覧を渡す必要があるときは、カタログから生成する（[`agentflow/src/agentflow/common/config.py`](../agentflow/src/agentflow/common/config.py) の `prompt_block()` が例）。

## 6. エージェントの出力は構造化して検証する

- 後続の処理で使う結果は、自由文を正規表現で拾わず、JSON Schema・構造化出力・専用ツール呼び出し（「完了」ツール等）で受け取る。
- 受け取った値はスキーマで検証し、失敗したら再試行するか明示的に失敗扱いにする。黙って既定値で埋めない。

## 7. ログと状態

- 1 回の実行ごとに、**実際に使ったモデル ID（解決後）・プロバイダ・セッション ID・ターン数・コスト／トークン数・終了理由** をログに残す。
- SDK が解決後のモデル ID を返さない場合（Cline 等）は、指定したモデル ID を記録する。
- ログに API キーやトークンを出さない。設定の表示でも秘密情報は有無だけを出す。
- 反復するワークフローは起動ごとに実行 ID を振り、1 呼び出し 1 行のログと、起動単位の記録（条件・状態の推移・終わり方）をその ID で結ぶ。
- ログは `logs/`、状態（SQLite 等）は `data/` に置く。どちらも gitignore 済み。相対パスはワークフローのディレクトリ基準で解決する。
  - 例外: `site-review` の記録は、どこから起動しても同じ台帳が続くよう、端末に 1 か所の場所に置く（[記録の扱い](../site-review/README.md#記録の扱い)）。
  - 例外: `automation` の時刻トリガーの履歴は、設定 YAML がどこにあっても無関係なフォルダに書かないよう、状態とログをまとめて YAML と同じフォルダの `timer-history/` に置く（`history_dir` で変更でき、見本は `../data/timer`）。

## 8. テスト

- 単体テストは実 API を呼ばない。SDK の呼び出しは差し替え可能にし（関数を引数で受ける等）、テストではスタブを渡す。
- 設定の読み込みテストは、一時ディレクトリに書いた TOML を明示パスで読む。開発者の `config.toml` や `.env` に依存させない。
- `config.example.toml` がそのまま読み込めて検証を通ることをテストする（見本の腐敗を防ぐ）。
- 実 API を使う確認が要るときは別のテスト（`pytest -m live` 等）に分け、既定では実行しない。

## 9. ディレクトリとドキュメント

- ワークフローごとに `AGENTS.md`（または `README.md`）と、`@./AGENTS.md` だけを書いた `CLAUDE.md` を置く。
- `AGENTS.md` には、セットアップ手順（`cp config.example.toml config.toml`、`cp .env.example .env`）、実行コマンド、設定キーの説明への導線を書く。設定キーの詳細は見本ファイルのコメントを正とし、二重に書かない。
- 新しいワークフローを足したら [README](../README.md) の一覧に追加する。

## 既存コードの移行

2026-11-20 時点で残る食い違いは次のとおり。次に手を入れるときに揃える。

| ワークフロー     | 現状                                                                                      | 揃え方                                         |
| ---------------- | ----------------------------------------------------------------------------------------- | ---------------------------------------------- |
| `playwright-app` | `scripts/vertical_slice/config.py` に既定モデル ID を直書きし、環境変数でも実 ID を受ける | カタログと見本設定を設け、エイリアスで指定する |
