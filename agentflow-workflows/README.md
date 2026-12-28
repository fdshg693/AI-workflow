# agentflow-workflows

コーディングエージェントに目標を渡し、別セッションで作業を進めさせるコマンド集。大きな目標も、1 タスクごとに新しいセッションで呼び直しながら、全部終わるまで自動で繰り返す。

使えるエージェントは Claude・Codex・Cursor・Copilot・Cline・Antigravity で、設定で切り替える。

## ワークフロー

| やりたいこと                                                 | ワークフロー         |
| ------------------------------------------------------------ | -------------------- |
| 設定と認証を確かめる。読み取り専用で 1 回だけ質問する        | `minimal_agent`      |
| 目標をタスクに分けて、1 件ずつ最後まで進める                 | `todo_runner`        |
| タスクごとにモデルを変える。大きいタスクを途中でさらに分ける | `todo_detail_runner` |
| 依頼からプランを作り、承認の後、実装と報告まで進める         | `plan_runner`        |
| アンブレラ（AI リポジトリ）のコードを自動でリファクタする    | `auto_refactor`      |

迷ったら `todo_runner` から始める。それぞれの特徴と選び方は [ワークフローの使い分け](docs/workflows.md)。

## はじめ方

アンブレラのルートで実行する。Claude を使う場合の手順で、認証は claude CLI のログインか `ANTHROPIC_API_KEY` のどちらかでよい。

```sh
cp workflow/agentflow-workflows/config.example.toml workflow/agentflow-workflows/config.toml
uv sync --package agentflow-workflows --extra claude

uv run agentflow-workflows list                               # 一覧（課金なし）
uv run agentflow-workflows minimal_agent "このフォルダには何がある？"   # 動作確認
```

動いたら、目標と作業フォルダを渡して反復させる。

```sh
uv run agentflow-workflows todo_runner "<目標>" --workdir <作業フォルダ> --max-iterations 5 --max-total-cost-usd 10
```

Claude 以外のエージェントの準備と、ほかのリポジトリで使うためのインストールは [AGENTS.md のセットアップ](AGENTS.md#セットアップ) にある。

## 使う前に知っておくこと

- **課金される。** 設定の見本のままだと、1 回の呼び出しの上限は $5、反復は最大 20 回。初めての目標では、上の例のように反復回数と総額を絞る。総額の上限（`--max-total-cost-usd`）が使えるのは Claude だけ。
- **作業フォルダのファイルを書き換える**（`minimal_agent` を除く。`auto_refactor` は使い捨てのクローンの中だけ）。先に未コミットの変更を片付けておく。
- **「全タスク完了」は、正しくできたという保証ではない。** 差分は自分で確かめる。`--verify "<テストのコマンド>"` を付けると、反復ごとにテストを実行し、失敗を次の回に伝える。
- **`plan_runner` は権限が広い。** シェル・スキル・自分の設定を使い、今のブランチにコミットする（push はしない）。自分の作業ツリーで、自分で起動するときだけ使う。
- **途中の質問に答えられる。** `todo_runner` と `todo_detail_runner` に `--ask` を付けると、エージェントが迷ったときに質問してくる。別の端末で `agentflow-workflows asks reply <run_id>` を動かして答える（Claude と Codex だけ）。

## 結果を見る

`minimal_agent` と `auto_refactor` のほかの実行は記録に残る。

```sh
uv run agentflow-workflows runs list            # 実行の一覧
uv run agentflow-workflows runs show <run_id>   # 反復ごとの結果・費用・止まった理由
```

## もっと知りたいとき

| 知りたいこと                     | 読むもの                                                   |
| -------------------------------- | ---------------------------------------------------------- |
| ワークフローの特徴と使い分け     | [docs/workflows.md](docs/workflows.md)                     |
| オプションの一覧                 | `agentflow-workflows <ワークフロー> --help`                |
| 設定できる項目                   | [config.example.toml](config.example.toml) のコメント      |
| 実行記録の詳しい読み方           | [docs/runs.md](docs/runs.md)                               |
| 実行中の質問への答え方           | [docs/asks.md](docs/asks.md)                               |
| どのモデルを選ぶか（実測の比較） | [dogfood/model-comparison.md](dogfood/model-comparison.md) |
| 開発の規約・テスト・全体の構成   | [AGENTS.md](AGENTS.md)                                     |
