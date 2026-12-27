---
type: Rough Plan
status: promoted
---

# agentflow の出力に残っている課題 ラフプラン

## 何がしたいか（ざっくり）

2026-12-27 に `--show final|tools`、ツールの入力の要約、最後の応答のイベント `final` を足した（完了したプラン `agentflow-output`。`e6b932f` までの履歴にある）。そのとき対象外にしたものと、確かめられなかったものを集める。互いに独立しているので、困ったものだけを直せばよい。

## 決めるだけのもの

- **`minimal_agent` は claude でファイルを読む質問に答えられない。** `config.example.toml` の `[workflows.minimal_agent.components.agent]` が `limits.claude = { max_turns = 1, ... }` で、`Read` を呼んだ時点で `limit_exceeded`（`max_turns`）になる。haiku で確認し、5 に上げると 2 ターンで答えた（約 $0.01）。
  - 上げる案: `--show final` で答えをほかのコマンドへ渡す使い方がしやすくなる。暴走は `max_budget_usd` で止まる。
  - 上げない案: 動作確認だけなら 1 ターンで足りる。
  - 上げるなら、cursor・copilot の 1（コメントアウトの見本）もそろえるかを決める。各端末の `config.toml` は Git に無いので、別に直す必要がある。

## 直すもの

- **agy のツールの入力が出ない。** `cores/agy/core.py` は `tool` イベントにツール名だけを渡している。
  - 先に `agy` のある端末で 1 回動かし、`step_update` に入力が載るかと、その項目名を見る（mac には `agy` が無い）。推測で項目名を書かない。
  - 載っていれば、加工せずに `input=` で渡す。要約は共通層がする。
- **copilot の発話が細かい行に分かれる。** `cores/copilot/core.py` が本文の断片（`delta_content`）ごとに `text` を流すので、`--show tools` の画面で `agent:` の行が断片の数だけ並ぶ。
  - 完成まで待って流すと、タイムアウトなどで止まった回の途中の本文が、画面からも記録からも消える。まとめるなら、止まったときに溜めた分を流す処理が要る。
  - `--show final` なら影響は無い。

## 足すもの: ツールの結果

- 形は決めてある。種類 `tool_result` のイベントと、`--show` の 3 つ目の値として足す（`command.py` の `SHOW_PRINTERS`）。今の 2 つの値の意味は変えない。
- 先に決めること: 結果は長く、秘密情報も入りやすい。どう切り詰めるか、`events.jsonl` にも記録するか、画面だけにするか。
- `print_event` は知らない種類で `KeyError` になる。新しい種類を流す変更と同じコミットで直す。
- 優先度は高くない（ユーザー）。
