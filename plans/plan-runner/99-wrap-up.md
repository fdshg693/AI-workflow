---
type: Plan Step
---

# 最後のステップ: 報告と削除の確認

手順は [plan-execution.md「完了後の後片付け」](../../../plans/guides/plan-execution.md#完了後の後片付け最後のステップ)。

## 報告事項

- [ ] claude 以外のコアでも `full` を使えるようにする（プラン作成時に対象外にした）。codex は、作業先の外にある `.git` への書き込みとネットワークの扱いを先に決める
- [ ] `full` の実行では、呼び出しのたびに利用者の通知のフック（`~/.claude/hooks/notify.py` など）が動く。うるさければ、フックの側（`agent-compat`）で `CLAUDE_CODE_ENTRYPOINT` が `sdk-` で始まる起動を外す

- [ ] 自分の `config.toml`（`~/.config/agentflow/` など）には `[workflows.plan_runner]` が無いので、見本から写すまで `plan_runner` は起動しない（Step 3）。この端末は Step 4 で追記した。ほかの端末ではまだ要る
- [ ] Windows では、変更の前から agentflow のテスト 26 件と agentflow-workflows のテスト 4 件が失敗する（パスの区切り・改行・`fcntl` など。Step 3 で気づいた。このプランの変更とは無関係）
- [ ] Windows では、`auto_refactor` のテストは `fcntl` が無くて多くが失敗し、途中で止まって終わらないこともある。上の件数には入っていない（Step 5）

## 完了記録
