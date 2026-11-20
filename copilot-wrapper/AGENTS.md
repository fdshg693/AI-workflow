# Copilot SDK BYOK ラッパー

`@github/copilot-sdk` で BYOK モデルを呼び出す CLI。モデルとプロバイダは `config.toml`、秘密情報は `.env` に置く。`lib/config.mjs` が設定を検証し、`lib/run.mjs` が上限と使用量を管理する。

## セットアップ

```powershell
pnpm install --filter copilot-wrapper-byok
Copy-Item workflow\copilot-wrapper\config.example.toml workflow\copilot-wrapper\config.toml
Copy-Item workflow\copilot-wrapper\.env.example workflow\copilot-wrapper\.env
```

`config.toml` のモデル ID・プロバイダ・上限を編集し、必要な API キーを `.env` に設定する。設定項目は [config.example.toml](config.example.toml) を参照。`.env` の既存設定は `COPILOT_BYOK_MODEL` → `[models.<alias>].id`、`COPILOT_BYOK_PROVIDER_TYPE` → `[providers.<name>].type`、`COPILOT_BYOK_BASE_URL` → `base_url`、`COPILOT_BYOK_WIRE_API` → `wire_api`、`COPILOT_BYOK_AZURE_API_VERSION` → `azure_api_version`、`COPILOT_USE_LOGGED_IN_USER` → `[copilot].use_logged_in_user` へ移す。モデル ID を登録後、`COPILOT_BYOK_MODEL` は削除するかエイリアスに変える。旧環境変数と CLI オプションは一時上書きとして使用でき、CLI が優先される。空文字は無視する。

## 実行

```powershell
node workflow\copilot-wrapper\main.mjs --model standard -p "1+1="
# API キー不要の Ollama（config.toml でモデルを登録する）
node workflow\copilot-wrapper\main.mjs --model ollama -p "Hello!"
node workflow\copilot-wrapper\main.mjs --tool get_time --stream --json -p "現在時刻を教えて"
pnpm --filter copilot-wrapper-byok test
```

`--help` でオプション、`--list-tools` でツール一覧を表示する。`--api-key` は互換性のため残しているが、コマンド履歴やプロセス一覧に秘密が露出し得るため環境変数を推奨する。使用量・終了理由は標準エラーに JSON で記録する。トークン上限は使用量イベント受信後に判定するため超過する場合がある。タイムアウトはセッション作成後の送信・応答待ちに適用する。

## 権限ポリシー（既定）

非対話実行のため、`onPermissionRequest`に既定のポリシーを設定している（`main.mjs`の`makePermissionHandler`）。

- `read` / `custom-tool`（`--tool`で有効化したツール自身の呼び出し） → 自動承認
- それ以外（`shell` / `write` / `mcp` / `url` 等、Copilot CLIの組み込みツール）→ 既定は拒否（モデルへフィードバックを返す）
- `--approve-all`を付けると`approveAll`（SDK組み込み）を使い、全リクエストを自動承認する。ファイル書き込みやshell実行までモデルに許可することになるため、信頼できるBYOKモデル・用途でのみ使用する。

## 既知の問題: pnpm環境での`@github/copilot`プラットフォームパッケージ解決

`@github/copilot-sdk`はランタイム本体（`@github/copilot-win32-x64`等、OS/アーキ別パッケージ）を自分自身のファイル位置から`import.meta.resolve`で探すため、pnpmの隔離されたnode_modules構成では見つからず`Could not resolve a @github/copilot platform package`で失敗する（npmのフラットインストール前提の実装で、pnpmのstrict node_modulesと相性が悪い）。

このリポジトリでは以下で回避している。

1. `package.json`で`@github/copilot`をこのパッケージの直接の依存関係として明記する（`@github/copilot-sdk`の推移的依存だけでは不可視）。
2. `lib/cliPath.mjs`の`resolveBundledCliPath()`が、直接依存として解決できる`@github/copilot`のインストール位置から、同じnode_modules内の兄弟パッケージとしてプラットフォーム別バイナリのパスを自前で組み立てる。
3. `main.mjs`が起動時に`COPILOT_CLI_PATH`未設定なら上記で解決したパスをセットする（`COPILOT_CLI_PATH`はSDKが最優先で使う）。

`pnpm install --filter copilot-wrapper-byok`実行時に`koffi`（`@github/copilot-sdk`のFFI依存）のビルドスクリプト承認を求められた場合は、リポジトリルートの`pnpm-workspace.yaml`の`allowBuilds.koffi: true`で許可済み。
