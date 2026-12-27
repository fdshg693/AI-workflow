---
type: Plan Step
---

# Step 1: agy コアが子孫のプロセスを残さないようにする

## やること

agy を新しいプロセスグループで起動し、終わるときはグループごと止める。グループの起動とシグナルの送り方は copilot_cli コアにあるので、共通層に移して両方で使う。

プラン作成時に、孫プロセスを起動する偽の `agy` で確かめた。キャンセルでも正常終了でも、孫は生き残った。実際の `agy` が孫を残すかは確かめていない。コアはシェルと MCP を拒否しているので、残るとすればフックなどに限られる。

## 読むべきファイル・実行推奨Grep

**今の止め方を変えすぎないため（優先度: 高）**

- 読む: `agentflow/src/agentflow/cores/agy/core.py` の `_close_process` と `run` — 正常終了では自分で終わるのを待ち、上限とキャンセルでは SIGTERM から始める
- 読む: `agentflow/src/agentflow/cores/copilot_cli/core.py` の `_process_options`・`_signal_group`・`_stop` — 移す元

**テストの書き方をそろえるため（優先度: 中）**

- 読む: `agentflow/src/agentflow/cores/copilot_cli/test_copilot_cli_core.py` の `os.kill(pid, 0)` の前後と `testdata/fake_copilot.py` — 孫が消えたことの確かめ方
- 読む: `agentflow/src/agentflow/cores/agy/test_agy_core.py` の `FAKE_AGY` と `fake_agy`

## 触るファイル

### 新規

- `agentflow/src/agentflow/common/process.py` — 新しいグループで起動する引数と、グループへのシグナル
- `agentflow/src/agentflow/common/test_process.py`

### 変更

- `agentflow/src/agentflow/cores/copilot_cli/core.py` — 共通層のものを使う
- `agentflow/src/agentflow/cores/agy/core.py`、`test_agy_core.py`
- 文書: 「ルール更新ポイント」のとおり

## 決定事項・注意点／落とし穴

| 決定                                                           | 理由                                                                                              |
| -------------------------------------------------------------- | ------------------------------------------------------------------------------------------------- |
| 共通にするのは起動の引数とシグナルだけ。待つ順番は各コアに残す | agy は正常終了のときに自分で終わるのを待つ。copilot_cli は常に SIGTERM から始める                 |
| 親が終わった後も、最後に 1 回グループへ SIGKILL を送る         | 今の `_close_process` は親が終わっていれば何もしないので、正常終了でも孫が残る                    |
| `common/verify.py` はまとめない                                | 同期の処理で、Windows では `taskkill` で木をたどる。まとめると、どちらかの Windows の動きが変わる |

- 新しいグループにすると、端末の Ctrl+C は agy に直接届かなくなる。コアのキャンセルの処理だけで止まることをテストで確かめる。
- Windows で止まるのは、今と同じく直接の子だけ。残る課題として報告事項に書いてある。ただし共通の起動引数を使うと、agy も新しいプロセスグループになり、Ctrl+C の届き方は変わる。
- `_close_process` は 1 回の実行で 2 度呼ばれる。2 度目の SIGKILL が失敗しても無視する。

## ルール更新ポイント

- `agentflow/src/agentflow/common/AGENTS.md`: `process.py` の行
- `agentflow/src/agentflow/cores/AGENTS.md`: CLI のバイナリを起動するコアは `common/process.py` を使い、子孫ごと止めること（cline の Node のブリッジは対象外）
- `agentflow/src/agentflow/cores/agy/AGENTS.md`: 「挙動」に、グループごと止めること

## 作業単位

- [ ] `common/process.py` を作って copilot_cli を載せ替え、agy をグループで止める（テストと文書を含む）

確認:

- 孫を残す偽の `agy` で、正常終了・上限・キャンセルの 3 つとも孫が消えること。直す前のコードでは落ちること。
- 実際の `agy` で `minimal_agent` を 1 回動かし、成功することと、`agy` のプロセスが残らないことを見る。利用枠を使うので、実行前にユーザーに伝える。

## 進め方

- **実行主体**: メインエージェント。
