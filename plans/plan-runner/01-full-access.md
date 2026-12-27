---
type: Plan Step
---

# Step 1: スキルとシェルを使える権限 `full` を足す

## やること

agentflow の `access` に `full` を足し、claude コアで、普段の Claude Code と同じ道具（スキル、シェル、サブエージェント、Web、`CLAUDE.md`、フック）を使えるようにする。

## 試行で分かったこと（2026-12-28）

今入っている SDK（0.2.201、Claude Code 2.1.354）と haiku で、`workflow/` を作業先にして 1 回動かした（$0.006）。次が同時に動いた。

- `setting_sources=["project"]` で `AGENTS.md` の内容が最初から入り、`.claude/skills/` のスキルが見える。`skills` に渡した名前だけに絞れる
- `committing` スキルの読み込みと、シェルでの `git` の実行。確認のための停止は起きない（`permission_mode="dontAsk"` と許可リスト）
- PreToolUse フックでのコマンドの拒否。ただし文字列で探すと、`echo 'git push'` まで止まった
- JSON Schema を渡した、構造化した答え（`output_format`）

残っていた項目（`user` の設定、プロジェクトのフック、作業先の外への編集、質問ツールとの併用、サブエージェント、Web）も、実装後に実 API で確かめ、すべて動いた。結果と守れないことは `cores/claude/AGENTS.md` の `full` の節。

## 計画との差分

- `agentflow-workflows asks answer` はコアに書かない（コアは使う側を知らない決まり）。`IterationCall` / `run_agent()` の `denied_commands` に、使う側が語の並びで渡す。
- 構造化した答えは、`full` とは別の能力（`capabilities.answer_schema`）にした。`review`（`read-only`）でも使うため。
- 答えの形が最後まで合わなかった回は `status = "success"` のまま、`answer_error` に理由を入れる。`failed` だとループが中断し、使う側が扱いを決められない。
- `full` のシステムプロンプトは、Claude Code の既定の文に足す形にした。道具の使い方や環境の説明が要るため。
- 通知のフックは、agentflow の側では消さない。環境変数 `CLAUDE_CODE_ENTRYPOINT` で判別できるので、消すならフックの側で行う（99 の報告事項）。
- 触ったファイルに `cores/claude/shell_guard.py`（新規）と、`result.json` に答えを残すための `common/run_record.py`・`docs/run-records.md` を足した。

## 読むべきファイル・実行推奨Grep

**足す場所を決めるため（優先度: 高）**

- 読む: `agentflow/src/agentflow/cores/claude/core.py` — `TOOLS`、`build_options()`、保護のフック
- 読む: `agentflow/src/agentflow/common/interface.py`・`run.py` — `Access`、`CoreCapabilities`、対応しないコアを断る書き方（`write_scope`・`ask` が前例）
- Grep: `request\.access|access ==` — 7 つのコアが値をどう見ているか。知らない値を `read-only` か書き込み可として黙って扱うコアがある

**SDK の決まりを確かめるため（優先度: 中）**

- 読む: `claude-agent-sdk` スキルの `skills`・`permissions`・`hooks` のページ

## 触るファイル

### 変更

- `agentflow/src/agentflow/common/interface.py`・`run.py` — `full`、`capabilities.full_access`、構造化した答えの受け渡し、対応しないコアの拒否、`run()` の契約の docstring
- `agentflow/src/agentflow/common/loop.py` — `IterationCall` に答えの形（schema）を足し、`run_agent()` に渡す
- `agentflow/src/agentflow/common/fake_core.py` — `full` と構造化した答えのテスト用の対応
- `agentflow/src/agentflow/cores/claude/core.py` — `full` のときの SDK の設定、禁止コマンドのフック、設定キー
- 上の各テストと、`cores/test_core_contract.py`
- `agentflow-workflows/config.example.toml` — 足した設定キーの説明
- `docs/coding-conventions.md`、`cores/AGENTS.md`、`cores/claude/AGENTS.md`

## 決定事項・注意点／落とし穴

| 決定                                                                                                                                   | 理由                                                                                                          |
| -------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------- |
| `full` は、呼び出すワークフローがコードで選ぶ。設定や `--model` では広げられない                                                       | `todo_runner` などが、設定の書き間違いでシェルを持つのを防ぐ                                                  |
| 対応しないコアでは `run_agent()` が `ValueError` にする                                                                                | 黙って狭い権限で動くと、途中で「できない」と分かる                                                            |
| 許可の方式は `dontAsk` と許可リスト。`bypassPermissions` は使わない                                                                    | 確認待ちで止まらず、許可していないものは拒否される。規約の 4 とも合う                                         |
| `full` では `user`・`project`・`local` の設定を読む。ほかの権限は今までどおり何も読まない                                              | `web-lookup` などの個人のスキルと、`~/.claude/CLAUDE.md` の決まりも要る。再現性より、普段と同じ動きを優先する |
| `git push`・`--no-verify`・`gh` の書き込み・`agentflow-workflows asks answer` をフックで拒否する。コマンドを区切りと語に分けて判定する | push は頼まれたときだけ。自分の質問に自分で答えさせない                                                       |

- 禁止コマンドのフックは、うっかりを防ぐもので、安全の境界ではない。スクリプトに包めば通る。`full` は、このマシンでエージェントに普段の権限を渡すことだと文書に書く。
- `protected_paths` はシェルからは事前に止められない。事後検査だけになることを `cores/claude/AGENTS.md` に書く。
- 普段の設定を読むと、`Stop` などの通知のフックも動く。うるさければ、次のどちらで消すかをこのステップで決める（環境変数で判別させる、SDK の `settings` で上書きする）。
- 質問は agentflow の質問ツールに一本化する。`AskUserQuestion` は渡さない。
- 許可リストは、読み書きと検索、`Bash`、`Skill`、`Agent`、`WebFetch`、`WebSearch`。claude.ai のコネクタ（Gmail など）は、今までどおり常に外す。
- コアは、構造化した答えが無い・形が違うことを結果に出すだけにする。聞き直しは新しいセッションになり、書き込む役では作業を二重にするので、扱いは使う側が決める（Step 3）。

## ルール更新ポイント

- `docs/coding-conventions.md` の 4: `full` を使ってよいのは、ユーザーが起動し、本人の作業ツリーで動く実行だけ。「リポジトリ全体を渡さない」の例外になることも書く。ISSUE など外部の入力で起動するものでは使わない
- `cores/AGENTS.md`: `full` に対応するコアが守ること
- `cores/claude/AGENTS.md`: `full` の挙動、試行の結果、守れないこと

## 作業単位

- [x] 共通層: `full` と構造化した答え、対応しないコアの拒否
- [x] claude コア: `full` の設定と禁止コマンドのフック
- [x] 実 API で 1 回通し、「まだ確かめていない」項目を埋めて文書に反映する

## 進め方

- **実行主体**: メインエージェント。後のステップの前提になるので分担しない。
