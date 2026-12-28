---
type: Plan
status: implementing-in-progress
steps: # 上から実行順
  catalog: done # 設定の読み込み・見本・テスト・文書（workflow のコミット）
  register: done # アンブレラの registry への登録とポインタの更新（アンブレラのコミット）
  wrap-up: paused
---

# playwright-app のモデル指定を config.toml のカタログに移す 実装プラン

依頼: 「coding-conventions の『既存コードの移行』に残っている playwright-app を揃えて」

## やること

- **catalog**: `scripts/vertical_slice/config.py` に直書きした既定モデル ID をやめ、`playwright-app/config.toml`（見本は `config.example.toml`）のカタログから、エイリアスで選ぶようにする。`--model` と `AI_MODEL` もエイリアスだけを受ける。揃ったら、規約の「既存コードの移行」を消す。
- **register**: `config.toml` を、アンブレラの端末設定の一覧に登録する。CI で動くテストができるので、`fastapi` を月次更新の保留から外す。

既定で使うモデル（`gpt-6.1-terra`）と接続先（OpenAI）は変えない。

### 対象外

- 上限値（`MAX_TURNS_PER_STEP`・`MAX_STEP_ATTEMPTS`）の設定ファイル化と、API のタイムアウトの明示
- ガードレールの環境変数（`ALLOWED_DOMAINS`・`MAX_CONCURRENT_SESSIONS`・`IDLE_SESSION_TIMEOUT_SECONDS`）
- `scripts/internal/`（コスト集計）。`cost_summary --model` は、ログに残った実 ID で単価表を引くための指定なので、実 ID のままにする
- `SessionManager.create()` などの、ストーリーや記録を読めないときのセッション漏れ（既存の不具合。報告事項と `NEXT.md` に残す）

## 読むべきファイル・実行推奨Grep

**守る規約を確かめるため（優先度: 高）**

- 読む: `docs/coding-conventions.md` の 1（規則・解決順・見本の形）、2（起動時の検証）、7（ログ）、8（テスト）

**変える場所を洗い出すため（優先度: 高）**

- 読む: `playwright-app/scripts/vertical_slice/config.py`・`main.py`、`playwright-app/scripts/server/app.py`・`main.py`
- Grep: `AI_MODEL|DEFAULT_MODEL|get_model|get_api_key|get_base_url|OPENAI_BASE_URL`（`playwright-app/`、`--hidden` を付ける）

**検証の書き方を揃えるため（優先度: 中）**

- 読む: `agentflow/src/agentflow/common/validate.py` — 秘密情報のキーの検出と、`<パス>: <キー>: <理由>` のエラー形式（import はしない。書き方だけ合わせる）
- 読む: `site-review/pyproject.toml` の `[dependency-groups]` と `[tool.pytest.ini_options]` — テストの設定の例

**registry の書き方を確かめるため（register、優先度: 中）**

- 読む: アンブレラの `registry/local-configs.yaml` と `registry/device-setup.yaml` の `workflow-issue-to-pr`・`workflow-playwright-app`、`maintenance/docs/device-setup.md`
- 読む: `maintenance/docs/dependency-policy.md` の「月次から外す依存」、`maintenance/docs/ci-policy.md` の「メンバーやジョブを足すとき」

## 触るファイル

### catalog（workflow リポジトリ）

新規:

- `playwright-app/config.example.toml` — `[models]`（`default` と `[models.terra]`）と `[providers.openai]`
- `playwright-app/tests/test_config.py` — 設定の読み込みと、入口でのエラーのテスト

変更:

- `playwright-app/scripts/vertical_slice/config.py` — `DEFAULT_MODEL`・`get_model`・`get_api_key`・`get_base_url` を、`config.toml` の読み込み・検証と、エイリアスの解決に置き換える。ガードレールの 3 関数は残す
- `playwright-app/scripts/vertical_slice/main.py` — 解決したモデルとプロバイダから client を作る。`--model` の説明を直す
- `playwright-app/scripts/server/app.py` — `/run` と `/sessions/resume` で同じ解決を使う。遅延シングルトンの `_client` と `_get_client` をなくし、client を要求ごとに作る
- `playwright-app/scripts/server/main.py` — 起動時に `config.toml` を検査する。CLI と同じ書式で `logging.basicConfig`（INFO）を呼ぶ
- `playwright-app/pyproject.toml` — pytest の設定（`testpaths`、`scripts` を import するための `pythonpath`、`--import-mode=importlib`）と、`dev` グループの `pytest`。実行時の依存は足さない
- `playwright-app/justfile` — `env` で `config.toml` も見本から作る（Windows・Unix の両方。既にあれば何もしない）。単体テストのレシピ `unit-test`（`uv run python -m pytest`）を足す（`test` は生成済みの Playwright テスト用なので変えない）
- `playwright-app/.env.example` — `AI_MODEL` の行を消し、秘密情報だけにする
- `playwright-app/AGENTS.md`・`QUICKSTART.md`・`FEATURES.md`・`docs/vertical-slice-runner.md`・`docs/session-server.md` — 設定の場所、モデルの選び方、エラーになる条件、設定の変更がいつ効くか、`OPENAI_BASE_URL` を読まないこと、`just unit-test`
- `playwright-app/NEXT.md` — 対象外にした上限値と、セッション漏れの 2 件を「部分的にしか対応していない」に足す
- `docs/coding-conventions.md` — 「既存コードの移行」の節を消す（残りがこの 1 件だけのため）

### register（アンブレラ）

変更:

- `registry/local-configs.yaml` — `workflow/playwright-app/config.toml` を足し、`.env` の `reason` から `AI_MODEL` を外す
- `registry/device-setup.yaml` — `workflow-playwright-app` の `title`・`checks`・`fix`・`covers` に `config.toml` を足す
- `registry/versions.yaml` — `monthly_hold` の `pypi` から `fastapi` の項目を消す。`@playwright/test` は、CI で動くテストが無いままなので残す
- `uv.lock` — `dev` グループの `pytest` の分。ポインタ更新のコミットのフックが作り直す
- `docs/integrations/device-setup.md` — 生成物。フックが作り直す
- `workflow` のポインタ

### 変更しない

- `maintenance/docs/dependency-policy.md` — 規則どおりに項目を消すだけなので、直す所は無い
- `workflow/.gitignore` — `config.toml` は指定済み
- `playwright-app/docs/roadmap/` — 当時の記録なので、`AI_MODEL` の記述もそのまま残す
- `playwright-app/scripts/internal/model_pricing.csv` — 応答の実 ID で引く表なので、実 ID のままでよい
- `plans/plan-runner/` — 進行中の別のプラン

## 決定事項・注意点／落とし穴

| 決定                                                                                                                                                                                                         | 理由                                                                                                                                                                                                               |
| ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `config.toml` は `playwright-app/` 直下に固定し、探索・`--config`・`init` は作らない                                                                                                                         | この場所だけで動かすアプリ。clone の外の設定は、他のリポジトリから使うものの決まり                                                                                                                                 |
| モデルの優先順は `--model` → `AI_MODEL` → `models.default`。どれもエイリアス。空文字の `AI_MODEL` は未設定とみなす                                                                                           | 規約の解決順。`AI_MODEL` は一時的な上書きとして残す                                                                                                                                                                |
| 実 ID を渡されたら、使えるエイリアスの一覧を付けてエラーにする。実 ID からの読み替えはしない                                                                                                                 | 黙って読み替えると、直書きの指定が残る                                                                                                                                                                             |
| 見本のモデルは `terra`（`gpt-6.1-terra`）の 1 つ。足し方はコメントで示し、単価表にも足すよう書く                                                                                                             | 今の既定を変えない。単価表に無いモデルは、コスト集計が `default` 行の単価で計算してしまう                                                                                                                          |
| プロバイダは `base_url` と `api_key_env` を必須にし、client にいつも明示して渡す                                                                                                                             | 省けるようにすると、SDK が環境変数 `OPENAI_BASE_URL` を読み、設定に無い接続先へ送る                                                                                                                                |
| `OPENAI_BASE_URL` は読まなくする。空でない値があり、`config.toml` の `base_url` と違うとき（末尾の `/` の差は無視）は、無視することを警告で 1 行出す。文書にも「接続先は `config.toml` の `base_url`」と書く | 接続先はプロバイダごとに決まる。環境変数で全体を上書きすると、別のプロバイダのキーを送りうる。黙って無視すると、送信先が変わったことに気づけない。警告に変数の値は出さない（URL に認証情報が入っていることがある） |
| 検証は標準の `tomllib` と `dataclass` で書く。agentflow や pydantic には頼らない                                                                                                                             | 項目が少なく、実行時の依存を増やすほどではない                                                                                                                                                                     |
| `pytest` は `playwright-app` の `dev` グループに足す（`site-review` と同じ。`uv.lock` が変わる）                                                                                                             | `just setup` はこのフォルダで `uv sync` を実行し、`.venv` から `pytest` を外す（一時の環境で確認済み）。`--with pytest` をレシピに書くだけでは、CI と同じ `uv run pytest` が手元で動かない                         |
| サーバーは、設定を**要求ごと**に読み、client もそのつど作って、終わったら閉じる。`_client` のシングルトンはなくす                                                                                            | 使い回すと、プロバイダを変えたときに、新しいモデル ID が古い接続先とキーで送られる。1 回の実行は数分かかるので、作り直す手間は問題にならない                                                                       |
| `fastapi` は、規則どおり `monthly_hold` から消す                                                                                                                                                             | `/sessions/resume` のテストが FastAPI のアプリを CI で動かすので、「CI にテストを足したら、ここから消す」に当たる                                                                                                  |
| サーバーは、`config.toml` が壊れていれば起動時に止める。**無ければ**警告を出して起動し、AI を使う要求だけエラーにする                                                                                        | `just server` の `/snapshot`・`/command` は、今も API キー無しで使える。その使い方を壊さない                                                                                                                       |
| 規約の節は、空の表を残さず、節ごと消す                                                                                                                                                                       | 残りが 0 件。また食い違いが見つかれば、そのとき書けばよい。ほかの文書からのリンクは無い                                                                                                                            |

- **検証すること**: 未知のキー、型違い、空文字、`default` の指し先、`provider` の指し先、秘密情報らしいキー（`*_key`・`*_token`・`*_secret`）。エラーには、設定ファイルの絶対パスとキー名を入れる。`config.toml` が無いときは、探したパスと作り方（`just env`）を出す。
- **API キーが無いとき**: `api_key_env` の環境変数名と、`.env` の絶対パスを出す。キーの検査はカタログの検証と分け、キーが無くても設定の検証だけは通せるようにする。
- **CLI は、ブラウザを開く前に落とす**。設定の誤りはトレースバックでなく、1 件の説明と非 0 の終了コードにする。`--help` は設定が無くても動くようにする。
- **`/sessions/resume` のセッション漏れ**: 今は `sessions.create()` の後で client とモデルを解決する。`config.toml` が無いとセッションが残り、上限（既定 5）を食うので、解決を `create()` の前に移す。`/run` と `/sessions/resume` の設定エラーは、理由の付いた HTTP 500 で返す。
- **設定の変更が効く時点**（文書にも書く）: `config.toml` の変更は、サーバーを再起動しなくても次の要求から効く。起動時に無かったものを後から作ったときも同じ。実行中の要求には効かない。`.env` は起動時にしか読まないので、キーを足したり変えたりしたら再起動が要る。
- **`app.py` を import しただけでは `config.toml` を要求しない**。モジュールの読み込み時に呼ぶのは、ガードレールの 3 関数だけのままにする。
- **`runner`・`step_runner` に渡す `model` は、解決後の実 ID**。`<out>.steps.jsonl` の `model`・`requested_model` の意味は変えない（コスト集計が読む）。エイリアス・実 ID・プロバイダ名は、実行の始めにログへ 1 行出す（CLI とサーバーで同じ処理から。サーバーでは `sessions.create()` より前）。キーの値は出さない。
- **サーバーのログ**: 今の `server/main.py` は logging を設定せず、uvicorn の既定の設定も自分のロガーだけが対象なので、アプリの INFO は捨てられている。`basicConfig` を足すと、既存の `session_server` や httpx の INFO も出るようになる（CLI と同じ）。uvicorn のロガーは親へ伝えないので、二重には出ない。
- **テスト**は、一時フォルダの TOML を明示したパスで読み、`AI_MODEL`・`OPENAI_API_KEY` を消してから動かす。開発者の `config.toml`・`.env` と実 API は使わない。含めるもの:
  - 見本がそのまま読めて、既定が `terra` に解決される
  - 優先順と、空文字の `AI_MODEL`
  - 上の「検証すること」と、実 ID を渡したときのエラー
  - client に、設定の `base_url` とキーが渡る（`OPENAI_BASE_URL` があっても変わらない）。値が違えば警告が出て、同じか空なら出ない
  - 設定が無いときの `/sessions/resume` が 500 になり、セッションが残らない。`fastapi` の保留を外す根拠になるので、関数を直接呼ばず `TestClient` で送る
  - 同じアプリのまま `config.toml` を作る・書き換えると、次の要求の client に新しい接続先・キー・モデルが渡る（client と `orchestrator` の呼び出しはスタブ）
- `TestClient` は、`httpx2` が無い環境では `openai` が入れる `httpx` で動き、非推奨の警告を出す（一時の環境で確認済み）。このための依存は足さない。
- `playwright.config.ts` の `testDir` は `./tests` だが、Playwright が拾うのは `*.spec.*`・`*.test.*` の JS/TS だけなので、`test_config.py` を置いても混ざらない。
- **壊れる変更**: 今ある環境では、`config.toml` を作るまで `just slice`・`just resume` が動かない。`.env` に実 ID の `AI_MODEL` があれば、それもエラーになる。`OPENAI_BASE_URL` でプロキシや互換サーバーを指定していた環境では、送信先が `config.toml` の `base_url`（見本は `https://api.openai.com/v1`）に変わる。同じ接続先を使うなら、`base_url` に書き写す。この端末には `.env` も `config.toml` も無い。完了の報告では、`just env` と `OPENAI_BASE_URL` の扱いの両方を案内する。
- **検証（catalog、課金なし）**:
  - `just unit-test` と、`playwright-app/` での `uv run pytest -q`（CI と同じ呼び方）が通ること
  - `just setup` の直後に当たる状態でも `just unit-test` が通ること。共有の `.venv` で `uv sync` を実行すると、ほかのメンバーのパッケージが 100 以上消え、動いている別の実行を壊しうる。`UV_PROJECT_ENVIRONMENT` に一時フォルダを指定して `uv sync` と `just unit-test` を続けて実行し、終わったらその一時フォルダを消す。`uv run pytest` は PATH にある共有の `.venv` の pytest を拾って通ることがあるので、この確認には使わない
  - `config.toml` が無い状態と、`--model gpt-6.1-terra`（実 ID）で CLI を起動し、ブラウザも API も使わずに説明を出して止まること
  - `config.toml` が無い状態で `just server` が警告を出して起動し、`/docs` が開けること。壊れた `config.toml` では起動時に止まること
  - `just server` の端末に、エイリアス・実 ID・プロバイダ名の行が出ること。ダミーの `OPENAI_API_KEY` を環境変数で渡して起動し、`/sessions/resume` に実在するストーリーと、存在しない `tasks_log` を送る。記録の読み込みで失敗するので、ブラウザも API も使わない。`OPENAI_BASE_URL` に別の URL を入れておけば、警告も同時に確かめられる
  - `just env` で 2 つのファイルができ、2 回目は何も変えないこと。確認のために作ったファイルは、元から無かったものだけ消す
  - 上の Grep をもう一度行い、残りがロードマップと、意図して残したものだけであること
- **検証（register）**: アンブレラのルートで、`just --justfile maintenance/scripts/justfile <レシピ>` の形で実行する。
  - `local-configs-check`・`device-setup-check`・`versions-check` が通ること
  - `workspace-test workflow/playwright-app` が通り、時間が目安の 60 秒に収まること。このメンバーのテストが CI で動くのは初めてなので、秒数を完了記録に書く。CI での時間は、PR を出したときにジョブのサマリーで見る
- **実 API での完走確認はしない**。モデル ID も接続先（SDK の既定と同じ `https://api.openai.com/v1`）も変わらず、要求の内容が変わらないため。しなかったことは完了記録に書く。
- **register は catalog のコミットの後**に行う。見本が Git に入っていないと、`check_local_configs.py` が落ちる。`local-configs.yaml` と `device-setup.yaml` は同じコミットにする（片方だけだと `check_device_setup.py` が落ちる）。
- catalog の後に `uv run` を使うと、アンブレラの `uv.lock` が書き換わる。register のコミットに入れる変更なので、戻さない。差分が `playwright-app` の `pytest` の分だけかを確かめる。
- register のコミットでは、`workflow` のポインタに、ほかのプランのコミットも一緒に入る。これは正本の「ポインタの更新が検査で止まったとき」で認められている。ほかの人の未コミットの変更で止まったら、退避せずに待つ。

## ルール更新ポイント

- `docs/coding-conventions.md`: 「既存コードの移行」を消す（catalog と同じコミット）。規則は変えない
- `playwright-app/AGENTS.md`: 「実行と課金」に、`config.toml` の置き場所、モデルはエイリアスで指すこと、`just unit-test` が課金なしで使えることを足す。設定キーの説明は見本のコメントを正とし、書き写さない

## 進め方

- **実行主体**: メインエージェント単独。
- `steps` の `catalog` は workflow リポジトリの 1 コミット、`register` はアンブレラの 1 コミット。どちらも `committing` スキルで行う。

## 報告事項

- [x] ターン数・試行回数の上限がコードの定数で、API のタイムアウトは SDK の既定（1 回 10 分・再試行 2 回）に任せている（プラン作成時） → 報告のみ（`NEXT.md` の「暴走とコストの上限が設定できない」に残した）
- [x] `model_pricing.csv` の `gpt-6.1-terra` の単価（入力 1.0・出力 5.0）が、`registry/models.yaml` の評価時点の写し（入力 2.0・出力 7.5）と違う。どちらが今の OpenAI の価格かは未確認（プラン作成時） → 報告のみ（`playwright-app/NEXT.md` に残した）

- [x] `SessionManager.create()` は、セッションを登録した後で `load_story()` を呼ぶ。存在しないストーリーや壊れた YAML を渡すと、例外の後もセッションが残り、上限（既定 5）を消費する。最終操作の時刻が記録されないため自動終了の対象にもならず、サーバーを再起動するまで消えない（`POST /sessions` も同じ）。`/sessions/resume` で `tasks_log` を読めないときも残るが、こちらは自動終了（既定 30 分）で消える。このプランでは直さず、`NEXT.md` に残す（プランのレビュー時） → 対応しない（対象外の既存の不具合。`NEXT.md` に残した）
- [x] `just setup` の `uv sync` は、共有の `.venv` からほかのメンバーのパッケージを外す。戻すには、アンブレラのルートで `uv sync --all-packages` を実行する（プランのレビュー時） → ルールに追記: `playwright-app/QUICKSTART.md` のセットアップ

## 完了記録

### catalog（2026-12-28）

- 「触るファイル」どおりに変えた。計画との差分は無い。アンブレラのポインタは、決定どおり register のコミットで進める
- 検証（課金なし）: `just unit-test` と `uv run pytest -q` が 38 件通過。`UV_PROJECT_ENVIRONMENT` に一時フォルダを指定した `uv sync` 直後も 38 件通過（一時フォルダは削除した）
- CLI は、`config.toml` が無いときと実 ID の `--model` のとき、ブラウザを開く前に終了コード 1 で止まった。`--help` は設定が無くても動く
- サーバーは、`config.toml` が無いと警告を出して起動し（`/docs` は 200、`/sessions/resume` は理由付きの 500）、壊れていると起動時に止まる。ダミーのキーと別の `OPENAI_BASE_URL` で、警告とモデルの行がログに出て、キーは出ないことを確かめた
- `just env` は 2 つのファイルを作り、2 回目は何も変えない。確認で作った `.env`・`config.toml` は消した
- アンブレラの `uv.lock` の差分は `playwright-app` の `pytest` の分（8 行）だけで、未コミットのまま register に残した

### register（2026-12-28）

- 「触るファイル」どおりにアンブレラの 1 コミットにした。`uv.lock` の差分は `playwright-app` の `pytest` の分だけ。`workflow` のポインタには、決定どおり plan-runner などのコミットも一緒に入る。計画との差分は無い
- 検証: `local-configs-check`・`device-setup-check`・`versions-check` が通過。`workspace-test workflow/playwright-app` は 38 件通過で 5 秒（pytest 本体は 2.4 秒。目安の 60 秒以内）。CI での時間は、PR を出したときにジョブのサマリーで見る（未確認）
- 実 API での完走確認は、このプランではしていない（モデル ID・接続先・要求の内容が変わらないため）

### 実装全体のレビューへの対応（2026-12-28）

- CLI の正常系の配線のテストが無いという指摘を採り、`tests/test_config.py` に通常実行と再開の 2 件を足した。`just unit-test` は 40 件通過。`base_url` を渡さない形と、実 ID の代わりに `model` を渡す形に `main.py` を一時的に崩すと、どちらも 2 件が落ちる

### wrap-up（2026-12-28）

- 完了した範囲: `playwright-app` のモデル指定と接続先を `config.toml` のカタログに移し、規約の「既存コードの移行」を消した。アンブレラの登録とポインタの更新も済んでいる
- 検証: 上の各節のとおり。最後の時点で `just unit-test` は 40 件通過
- 計画との差分: レビューの指摘で、CLI の正常系のテスト 2 件を足した。ほかは差分なし
- していないこと: 実 API での完走確認、CI でのテスト時間の確認、push
