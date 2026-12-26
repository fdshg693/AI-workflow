# auto-refactor

使い捨てのクローンで自動リファクタし、機械判定で採否を決める。使い方と検査の一覧は [README.md](README.md)、使いどころ・設計の理由・測った品質は [auto-refactor](../../maintenance/docs/auto-refactor.md)、回す手順は [running-auto-refactor](../../maintenance/plugin/skills/running-auto-refactor/SKILL.md) スキル。

## どこに何があるか

- `scope.toml` — 対象外のパスと理由、判定に使うファイル、生成物の作り直し方、テストの起動方法
- `gate.toml` — 判定の基準。値の決め方はファイルのコメント
- `config.example.toml` — モデル、役割ごとの上限、キャンペーンの上限。形式は agentflow と同じで、上限は `[workflows.auto_refactor]` に置く
- `prompts/` — 全役割に共通の `common.md` と、役割ごとに 1 ファイル。候補・仕様・差分などの材料はプログラムがユーザープロンプトに組み立てる
- `decisions.jsonl` — 次のキャンペーンにも効かせる見送り・破棄。手で書かず `share-decisions` で足す
- `auto_refactor/campaign.py` — サイクル・節目・終了・再開の順番
- `auto_refactor/picker.py` — 次の候補を選ぶ順番、`scout` での補充、対象の指定での絞り込み
- `auto_refactor/cycle.py` — 候補 1 件の処理。採否はここだけで決める
- `auto_refactor/agents.py` — エージェントの呼び出し。費用と時間の上限、利用上限の待ち、記録
- `auto_refactor/candidates.py`・`ledger.py` — 候補を作る・選ぶ、対象の指定（`Focus`）を確かめる、選ばないものを覚える
- `auto_refactor/plan.py` — `spec` と `review` の答えの検証、コミットメッセージ
- `auto_refactor/checkpoint.py` — 節目の検査と、落ちた原因を外す処理
- `auto_refactor/state.py`・`report.py` — 状態と証跡（`temp/auto-refactor/<id>/`）、`report.md`
- `auto_refactor/workspace.py` — クローンの作成・巻き戻し・片付け、変更前のツリーへの一時的な入れ替え（`at_tree`）
- `auto_refactor/testing.py` — テストのグループの選択と実行、変更前の結果（揺れるテスト・実行した行）
- `auto_refactor/measure.py` — 静的解析の実行と前後の比較
- `auto_refactor/guard.py` — 関数の守りの強さ（わざと不具合を入れる）
- `auto_refactor/surface.py` — 外から見える形
- `auto_refactor/shape.py` — 新しく作った関数・クラスの事実（レビューの確認事項になる）
- `auto_refactor/checks.py` — 差分だけを見る検査
- `auto_refactor/gate.py` — 検査を順に流す `Gate`
- `auto_refactor/trial.py`・`trials/` — 欠陥入りと正しい差分の見本を、ゲートとレビューに通す試験
- `tests/test_samples.py` — 良い変更と悪い変更の見本

## 役割

すべて新しいセッションで動き、シェルは持たない。テストや解析はプログラムが流して結果を渡す。

| 役割       | 権限     | 出すもの                                         |
| ---------- | -------- | ------------------------------------------------ |
| `scout`    | 読み取り | 1 パッケージの設計の問題（根拠の行と主張つき）   |
| `spec`     | 読み取り | 候補 1 件の仕様か、見送りの理由                  |
| `test`     | 書き込み | 変更前のコードで通るテスト（守りが足りないとき） |
| `refactor` | 書き込み | 仕様どおりの変更                                 |
| `review`   | 読み取り | 採否と、確認事項への答え                         |

## 規則

- エージェントの答えは、`plan.py`・`candidates.py` で検証してから使う。言っていることと判定が食い違うときは、採用しない側に倒す。
- レビューに実装者の説明を渡さない。
- エージェントの呼び出しは `without_connectors()` で包む。アカウントの claude.ai コネクタ（Gmail など）は `setting_sources=[]` でも入り、費用が倍になるうえ、無人のエージェントに見せる必要が無い。
- 状態を変えたら、次のエージェントの呼び出しの前に保存する（`Store.save`）。いつ強制終了しても、`heads`（最後に採用した時点）へ戻せば続けられる形を保つ。
- 証跡とログはクローンの外に置き、場所を明示して渡す。クローンは消してよいものとして扱う。
- 新しい経路を足したら、`tests/test_campaign.py` に `FakeCore` の台本で通すテストを足す。
- **判定の基準（`gate.toml`・検査）を変えるときは、`tests/test_samples.py` に見本も足す。** 悪い変更は、想定した検査で止まることまで確かめる。
- ゲートか、レビューのプロンプト・モデルを変えたら、`trial` を新しい ID で流し直す（課金を伴うので、先に費用を伝える）。測ったら [auto-refactor の「測った品質」](../../maintenance/docs/auto-refactor.md#測った品質)を版・モデル・件数と一緒に書き換える。`scout`・`spec`・`test`・`refactor` は `trial` では呼ばないので、変えたら小さな `run` で確かめる。
- **`decisions.jsonl` に写すのは、候補そのものに価値が無いか、扱えないと分かったものだけ。** 見送りと、意図的な複製などどう直しても通らない破棄がこれに当たる。仕組みの不具合・厳しすぎる判定・実装の失敗で破棄したものは、直す価値が残っているので `share-decisions --exclude` で外す。対象のコードが変わった判断は自然に効かなくなるので、消さなくてよい。
- 対象の指定（`Focus`）は、選ぶ範囲だけを変える。`scope.toml` の対象外・ゲート・レビューを指定で緩めない。候補にできない指定は `check_focus` で、状態を保存する前に断る。
- 仕組みを変えたら、コミットの前に、このパッケージの全テストに加えて、変更を当てたクローンで節目の検査（全テスト・全解析・コミット時の検査）を通す。子プロセスの環境の変更は、ほかのパッケージのテストだけを壊すことがある。
- レビューの根拠（`evidence`）は `report.md` に載り、監査はこれと差分だけで採否を判断する。項目を減らすときは、監査で足りなくならないかを確かめる。
- 調べられなかったものは合格にしない。ツールが動かない・結果が無いときは、例外か理由で不合格にする。
- 元のチェックアウトには書かない。Git・解析・テストは、`Workspace` の `root` の中のもの（クローンの venv とスクリプト）で動かす。起動側のものを使うと、元のチェックアウトを調べてしまう。
- 消す・戻す操作は `workspace.py` にだけ置き、目印（`workspace.json`）を確かめてから行う。
- 子プロセスは `proc.run()` で起動する。環境変数の掃除をここに集めている。
- `requires-python` は uv workspace 全体の範囲を決めるので、ほかのメンバーより狭くしない。
- `cognitive_threshold` は `maintenance/scripts/analysis/collectors/lizard.py`、`large_file_lines` は同じフォルダの `size.py`、`max_*` は ruff（`ruff-analysis.toml` と既定値）と同じ値にする（テストが確かめる）。`max_*` は `spec` に知らせるためだけに使い、判定は解析の結果でする。
- `plans/` のプランが終わったら、`scope.toml` の `plan` 付きの対象外を消す。`create` が警告を出す。
- テストの無いパッケージにテストを足して起動方法が特殊なら、`scope.toml` の `groups` に書く。uv workspace のメンバーは自動で入る。
