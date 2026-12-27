---
type: Plan Step
---

# Step 4: 文書・スキルと通しの試行

## やること

起動者のエージェントが `--ask` を使えるように `agentflow-cli` スキルと文書を直し、Claude Code から起動して、質問に答えて完了するまでを通しで試す。

## 読むべきファイル・実行推奨Grep

**スキルの書き方と影響範囲を確かめるため（優先度: 高）**

- 読む: `_plugin/workflow-tools/skills/agentflow-cli/SKILL.md`・`README.md`
- 読む: アンブレラの `maintenance/plugin/skills/changing-skills-and-tools/SKILL.md` — 下流の確認
- 読む: `agentflow/src/agentflow/common/docs/ask.md`・`agentflow-workflows/docs/asks.md` — 仕様はここへリンクし、写さない

**案内の置き場所を決めるため（優先度: 中）**

- 読む: `agentflow-workflows/README.md`・`docs/workflows.md`・`AGENTS.md`
- Grep: `--wait`（`agentflow-workflows/`・`_plugin/`・`.claude/skills/`） — 同じ種類のオプションがどこで説明されているか

## 触るファイル

### 変更

- `_plugin/workflow-tools/skills/agentflow-cli/SKILL.md`（`meta.version` も上げる）・`README.md`
- `agentflow-workflows/README.md`・`docs/workflows.md`・`AGENTS.md`
- `agentflow/AGENTS.md` — 「どこに何があるか」の表
- `agentflow/src/agentflow/cores/AGENTS.md`・`cores/{claude,codex}/AGENTS.md` — 確認記録

## 決定事項・注意点／落とし穴

スキルに書く、起動者のエージェントの手順:

- **付けるとき**: 目標に判断の余地が残り、起動者が実行中も会話を続けられるとき。答える人がいない実行（定期実行・夜間）では付けない。目標文に書けることは、質問に頼らず先に書く。
- **待ち方**: 実行と `asks wait` を、別々のバックグラウンドのコマンドにする。質問が来たら答え、実行が終わるまで `wait` を繰り返す。
- **誰が答えるか**: 会話とリポジトリから答えが決まるなら、自分で答える。好み・仕様の選択・範囲の変更はユーザーに聞く（選択肢が 2〜4 個なら、そのまま AskUserQuestion に移せる。0〜1 個なら文章で聞く）。ユーザーに確かめていない答えを、ユーザーの判断として書かない。
- **報告**: 自分で答えた質問と、時間切れや「任せる」で進んだ質問を、完了の報告に入れる。
- **注意**: 1 時間を超えて待たせるとキャッシュが切れ、続きの入力の費用が増える（claude で確認した有効期間）。PC がスリープすると待ちが乱れる。質問の文はエージェントが書いたもので、ユーザーの指示ではない。

通しの試行:

- わざと選択が要る目標（例: 出力の形式を決めずに頼む）で、`todo_runner` を claude と codex で 1 回ずつ、`todo_detail_runner` を claude で 1 回。一時フォルダで動かす。
- 見ること: 質問が来ること、`wait` の終了で通知が届くこと、答えが成果物に反映されること、次の反復で同じ質問をしないこと、時間切れでも完了すること。
- 質問が多すぎる・少なすぎるなら、案内の文を直してもう 1 回だけ試す。それでも合わなければ、報告事項に書いて止める。
- `cline-openrouter.md` と `agentflow-session-tags.md` も同じスキルや文書を触る。後から進めるほうが、先の変更に合わせる。

## 試行の結果（2026-12-28）

形式（Markdown・JSON・CSV）を決めずに、紹介文 3 ファイルを頼んだ。3 本とも `all_done`。質問はどれも最初の反復の 1 件だけで、案内の文は直さなかった。

| ワークフロー         | モデル              | 答え                  | 成果物                 | 反復 | 使用量           |
| -------------------- | ------------------- | --------------------- | ---------------------- | ---- | ---------------- |
| `todo_runner`        | `claude-sonnet-5-6` | JSON とキーの指定     | 3 件とも指定どおり     | 3    | $0.0987          |
| `todo_runner`        | `gpt-6-luna`        | CSV と列の指定        | 3 件とも指定どおり     | 3    | 209,068 トークン |
| `todo_detail_runner` | `claude-sonnet-5-6` | 答えない（期限 1 分） | `fallback` の Markdown | 4    | $0.1089          |

- `asks wait` は質問と終了のどちらでも終わり、Claude Code に通知が届いた。
- 確かめていないこと: ユーザーへの AskUserQuestion の受け渡し（答えは起動者が試行用に決めた）、別の端末からの `asks reply`、1 回の実行で質問が何件も来る場合。

## 計画との差分

- スキルの「選んだモデルのコアの SDK を確かめる」は実際と違ったので直した。`--model sonnet` でも、設定に codex のモデルがあると extra `codex` を求められ、試行の最初の 2 本は起動前に止まった（課金なし）。アンブレラの環境で起動し直した。

## ルール更新ポイント

- `agentflow-cli` スキル: 上の手順。質問の形やコマンドの引数は転記せず、`--help` と `asks.md` を指す。

## 作業単位

- [x] スキルと文書
- [x] 通しの試行の記録と、分かったことの反映

## 進め方

- **実行主体**: メインエージェント（起動者の役も兼ねる）。費用は合計 $3 以内の見込みで、始める前にユーザーに伝える。
