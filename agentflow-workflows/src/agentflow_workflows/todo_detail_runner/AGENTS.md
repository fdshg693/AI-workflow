# todo_detail_runner — detail モード付き TODO 駆動ループ

[`../todo_runner/AGENTS.md`](../todo_runner/AGENTS.md) と同じ「1 呼び出し = 1 タスク、終了ごとに新規セッション」だが、各タスクに `detail` と `model` を持ち、エージェントが必要なら TODO を詳細化できる。セットアップは [`agentflow-workflows/AGENTS.md`](../../../AGENTS.md#セットアップ)。

`todo.json` はアプリが所有する。エージェントには今回の 1 アイテムだけを JSON で渡し、結果は `RESULT.json`（`complete` / `split` / 初回のみ `plan`）で受け取る。分割時もアプリが当該アイテムだけを差し替え、id / status はアプリが振る。

## コンポーネント

呼び出しごとに、状況に応じて 3 つのどれかを使う。コンポーネントごとにモデル・上限を変えられる（例: 分割だけを強いモデルに任せる）。

| 名前      | 使う場面                                | 設定                                             |
| --------- | --------------------------------------- | ------------------------------------------------ |
| `plan`    | `todo.json` が無い（初回のタスク分割）  | `[workflows.todo_detail_runner.components.plan]` |
| `execute` | 対象タスクの detail が false / `"auto"` | `...components.execute`                          |
| `split`   | 対象タスクの detail が true             | `...components.split`                            |

## `todo.json` の保護

`run_agent()` に `protected_paths=(workdir/todo.json,)` を渡す。フック等を持つコア（`protection = "pre-deny"`）は事前に拒否し、どのコアでも共通層が実行前後の内容を比べて、変わっていれば元に戻す（`AgentResult.violations`）。違反した回は `RESULT.json` を適用せず、前進なし（停滞カウント）とする。旧版の PreToolUse フック（`agent.py`）はここには無く、`cores/claude` が同等以上のもの（Grep/Glob の glob・pattern も検査し、deny ルールも重ねる）を持つ。

## ファイル

- `todo_detail_runner.py` — CLI、各回の準備、RESULT の適用と前進判定を担当する。`component_for()` でコンポーネントを選び、反復実行と中断はコアの `common/loop.py` に任せる。TODO の読み込み・完了判定と引継ぎの読み取り・消去は [`../todo/`](../todo/AGENTS.md) を使う。テスト公開面もここから re-export
- `todo_state.py` — `todo.json` の保存・表示と complete / split / plan の差し替え
- `task_model.py` — タスクの `model` の検証と、省略時の値の決め方
- `result.py` — `RESULT.json` の契約解釈・読み込み・消去と TODO への適用
- `prompts.py` — システムプロンプトと 1 件（または初回 plan）向けプロンプト。ツール名は書かない
- `constants.py` — `RESULT.json` のファイル名と、`../todo/` から読み込んだ `todo.json` / `NEXT.md` のファイル名
- `todo.json.example` — `detail` / `model` 付きスキーマ見本。実行時の実体は `--workdir` 側
- `test_todo_detail_runner.py` — 旧版から移した差し替え・RESULT 契約のテストと、FakeCore でのループのテスト
- 同じフォルダのモジュールは相対 import（`from .todo_state import ...`）で読む

作業ディレクトリに実行中生成されるもの:

- `todo.json` — アプリだけが書く
- `NEXT.md` — 引継ぎ。次の反復の開始時にアプリが読んで空にする
- `RESULT.json` — エージェントが書く。適用後にアプリが消す

## `detail` の 3 モード

| 値    | JSON                            | エージェントの動作                                                                    |
| ----- | ------------------------------- | ------------------------------------------------------------------------------------- |
| false | boolean `false`（省略時もこれ） | 作業して `{"action": "complete"}`。分割禁止                                           |
| true  | boolean `true`                  | 作業せず `{"action": "split", "tasks": [...]}`。アプリが当該 1 件を子タスクへ差し替え |
| auto  | 文字列 `"auto"`                 | complete か split を一方だけ。両方は拒否                                              |

分割時の書き換え規則（アプリ側）: 対象 1 件をリストから外し、同じ位置に 2 件以上の子タスクを挿入する。新しい id は既存最大値 + 1 から振る。他タスクは触らない。エージェントが付けた id / status は捨てる。分割も「前進」とみなす。

## タスクごとの `model`

値は `allowed_models`（省略時はカタログ全体）のエイリアスだけ。planner / split にはこの候補だけを見せ（`Config.allowed_catalog()`）、`todo.json` の読み込み時と RESULT の適用時に同じ候補で検証する。エイリアスが指すコアで実行されるので、タスクごとにエージェントまで切り替わる。

| 場面                        | 使うモデル                                            |
| --------------------------- | ----------------------------------------------------- |
| タスクに `model` がある     | そのエイリアス（どのコンポーネントでも最優先）        |
| タスクに `model` がない     | `--model` → `components.<c>.model` → `models.default` |
| plan の子が `model` を省略  | `model` を付けない（実行時に上の行で決まる）          |
| split の子が `model` を省略 | 親タスクの `model`（親にも無ければ付けない）          |
| 候補に無いエイリアス        | 起動時 / RESULT 適用時に拒否                          |

タスクの `model` は `components.<c>.model` より優先されるので、planner が全タスクに付けると execute 用に設定したモデルが使われない。planner と split には「`model` は既定から変える理由があるタスクにだけ付け、理由が無ければ省略する」と伝える（`prompts.py`）。起動時に設定から決まるモデルを `meta.json` の `configured_models` に残し、`runs show` は実際に使ったモデルと違う反復を冒頭で知らせる（`--model` で上書きした実行では知らせない）。

旧版は省略した子に CLI の `--model` を書き込んでいた。コンポーネントごとのモデル設定を活かすため、移植版では書き込まない。

## 実行

```sh
agentflow-workflows todo_detail_runner "達成したい目標" [--model <エイリアス>]
```

`--workdir` は CWD 基準（既定 `./todo_detail_workspace`）。ほかのオプションは `--show` も含めて `todo_runner` と同じ（`--max-turns` は `limits.claude.max_turns` だけを全コンポーネントで上書きする）。実行結果はログディレクトリ（既定 `<project_root>/.agentflow/logs/`。[設定とログの場所](../../../../agentflow/src/agentflow/common/AGENTS.md#設定とログの場所)）の `agent.jsonl` に、`component` 付きで 1 呼び出し 1 行記録する。

`--commit`（反復ごとに差分をコミット。許可した接頭辞のブランチだけ。`todo.json` / `NEXT.md` / `RESULT.json` は含めない）と、`--verify "<コマンド>"`（反復ごとにコマンドを実行し、失敗を次の反復に渡す。`--require-verify` / `--fix-final-verify` / `--verify-timeout`）の仕様と注意は [反復ごとのコミットと検証](../../../../agentflow/src/agentflow/common/docs/commit-and-verify.md)。`--fix-final-verify` の修正反復のモデルは最後の反復と同じで、`RESULT.json` は書かせず適用もしない。プロンプトは `prompts.py` の `build_fix_prompt`。
