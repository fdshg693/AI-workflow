---
type: Rough Plan
status: drafting
---

# claude 以外のコアでも権限 `full` を使えるようにする ラフプラン

## 何がしたいか（ざっくり）

`plan_runner` は、スキル・シェル・利用者の設定を使える権限 `full` で動く。今 `full` に対応するのは claude コアだけで、ほかのコアを選ぶと起動時に理由を出して止まる。ほかのコアでも動かせるようにする。

`plan_runner` を作ったとき（完了したプラン `plan-runner`）は、claude で使えると分かってから、コアごとに別のプランにすると決めて対象外にした。claude では 2 件を最後まで通せた（[1 件目](../../../agentflow-workflows/dogfood/findings/20261228T112424Z-plan_runner-b7a9.md)、[2 件目](../../../agentflow-workflows/dogfood/findings/20261228T122553Z-plan_runner-2b65.md)）。

どのコアから始めるか、そもそも要るかは決めていない。使う見込みのあるコアが出たら、1 つずつ詳細プランにする。

## 守ること

[`cores/AGENTS.md` の契約](../../../agentflow/src/agentflow/cores/AGENTS.md#契約)が正。作ったときに決めた理由のうち、ほかのコアでも効くもの:

- `full` は、呼び出すワークフローがコードで選ぶ。設定や `--model` では広げられない。設定の書き間違いで `todo_runner` などがシェルを持つのを防ぐため。
- 確認をすべて飛ばすモードは使わない。確認待ちで止まらず、許可していないものは拒否される形にする。
- 禁止コマンドの判定は、うっかりを防ぐもので、安全の境界ではない。スクリプトに包めば通る。

## 分かっていないこと

- **`plan_runner` が使うほかの能力**: 質問（`--ask`）と、構造化した答え（`capabilities.answer_schema`）も要る。`answer_schema` に対応するのも今は claude だけ。`--ask` を広げる話は [backlog](../../../agentflow-workflows/dogfood/backlog.md) にある。`full` だけ対応しても `plan_runner` は動かないので、一緒に考える。
- **費用の上限**: `--max-total-cost-usd` は claude だけ。ほかのコアで何を上限にするか。
- **codex**: 今の `workspace_write` は、ネットワークを切り、書き込みを作業先に限っている（`cores/codex/core.py`）。サブモジュールや worktree では `.git` の実体が作業先の外にあり、コミットに書き込みが要る。`.git` への書き込みとネットワークの扱いを先に決める。
- **禁止コマンドを拒否する口**: claude はフックで、サブエージェントの分も止めている。同じことができる口が各コアにあるか。
