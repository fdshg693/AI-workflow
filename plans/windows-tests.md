---
type: Plan
status: implementing-in-progress
steps: # 上から実行順
  decide-auto-refactor: done # auto_refactor を Windows で動かすか、対象外にするかをユーザーと決める
  fix-expectations: done # テストの期待値を、パスの区切りと改行によらない形に直す
  auto-refactor: done # 決めたとおりに直す
  wrap-up: paused
---

# agentflow のテストを Windows で通す 実装プラン

## やること

`agentflow` と `agentflow-workflows` のテストが Windows でも全部通るようにする。今は前からの失敗が混ざり、変更で壊したのかを毎回見分ける必要がある。

2026-12-29 に Windows で流した結果（`auto_refactor` のフォルダを除く）:

| パッケージ            | 結果                              |
| --------------------- | --------------------------------- |
| `agentflow`           | 26 failed・719 passed・22 skipped |
| `agentflow-workflows` | 4 failed・382 passed              |

`auto_refactor` のフォルダのテストは、`fcntl` が無くて多くが失敗し、途中で止まって終わらないこともある（2026-12-28 の観察。件数と、止まるテストは調べていない）。

## 読むべきファイル・実行推奨Grep

**失敗の原因（優先度: 高）**

| テスト                                                                                            | 件数 | 原因                                                                                                                   |
| ------------------------------------------------------------------------------------------------- | ---- | ---------------------------------------------------------------------------------------------------------------------- |
| `common/test_loop_endings.py`                                                                     | 14   | 表示されるコマンドで、`\` を含む Python のパスが引用符で囲まれ、期待値の `<python>` が `'<python>'` になる（下の注意） |
| `cores/copilot/test_copilot_core.py`                                                              | 9    | エラー文の `/test/config.toml` が `\test\config.toml` になる                                                           |
| `common/test_run_record.py`・`cores/cline/test_cline_core.py`・`cores/cursor/test_cursor_core.py` | 3    | パスの区切り（`git` の返す `/`、`logs/cline_home`、`agentflow/.env`）                                                  |
| `todo_detail_runner/test_todo_detail_runner.py`                                                   | 1    | `/work/RESULT.json` が `\work\RESULT.json` になる                                                                      |
| `test_asks.py`                                                                                    | 1    | テストが `write_text` で書くので、改行が CRLF になる                                                                   |
| `test_cli.py`                                                                                     | 2    | `auto_refactor/state.py` の `import fcntl`                                                                             |

**`fcntl` の置き換え（優先度: 中）**

- 読む: `agentflow/src/agentflow/common/ask.py` の `_try_lock` — Windows では `msvcrt` を使う、すでにある実装
- 読む: `agentflow-workflows/src/agentflow_workflows/auto_refactor/state.py` の `lock`
- Grep: `killpg|start_new_session|/proc|/dev/` （`auto_refactor/`）— `fcntl` のほかに POSIX だけのもの

## 触るファイル

### 変更

- 上の表のテスト
- `auto_refactor/cli.py`（起動時に止める）・`state.py`（`fcntl` を使うときに読む）・`tests/conftest.py`（skip）・README、`agentflow-workflows` の `AGENTS.md`・`docs/workflows.md`

## 決定事項・注意点／落とし穴

- **決定（2026-12-29、ユーザー）**: `auto_refactor` は Windows の対象外にする。`fcntl` のほかに、プロセスの片付け（`/proc`・`ps -E`）、`.venv/bin/python`、`:` 区切りの `PATH` も POSIX 専用だった。起動時に理由を出して止め、テストは Windows で skip する。
- `test_loop_endings.py` は、同じ形の差分を 1 件だけ全文で確かめた。残りの 13 件に別の原因が隠れていないかは、直した後に見る。
- 原因はどれもテストの期待値の側に見える（`fcntl` を除く）。製品のコードの表示を `/` に揃えて通すことはしない。直すときに、利用者に困る表示でないかだけ確かめる。
- 直した後は、macOS か Linux でも流す。

## ルール更新ポイント

- `docs/coding-conventions.md` のテストの節: パスと改行を比べるときの書き方。

## 進め方

- **実行主体**: メインエージェント。

## 報告事項

- `running-auto-refactor` スキル（アンブレラ側）には、対象の OS を書いていない。Windows で起動すれば理由が出るので、追わない。

## 完了記録

- 2026-12-29 完了。残っていた失敗はどれもテストの期待値の側で、製品の表示は変えていない。`test_loop_endings.py` の 14 件に別の原因は無かった。

| パッケージ            | Windows                 | Linux（WSL）          |
| --------------------- | ----------------------- | --------------------- |
| `agentflow`           | 745 passed・22 skipped  | 762 passed・5 skipped |
| `agentflow-workflows` | 387 passed・245 skipped | 632 passed            |

Windows の 245 skipped は、すべて `auto_refactor` のフォルダのテスト。macOS では流していない。
