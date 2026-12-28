---
type: Plan Step
---

# Step 1: automation のテストと見本を直す

## やること

Windows で失敗する 9 件のテストを通るようにし、`timer.example.yaml` の `github-issue-poll` を、インストールした `automation` で起動する例にする。製品コードは変えない。

## 読むべきファイル・実行推奨Grep

**失敗の原因を確かめるため（優先度: 高）**

- 読む: `automation/tests/timer/test_timer_cli.py` の `test_macos_cli_reports_adapter_failures` — 4 件とも `LaunchAgents(...)` を作る所で落ちる
- 読む: `automation/automation/triggers/timer/backends/launchd.py` の `LaunchAgents.__init__` — `os.getuid()` を呼ぶ唯一の場所
- 読む: `automation/tests/timer/test_timer_history.py` の `history` フィクスチャと、`history.py` の `_read` — フォルダ名の記号は、SQLite の URI のエスケープを確かめるためのもの

**見本の書き方をそろえるため（優先度: 中）**

- 読む: `_plugin/workflow-tools/skills/issue-to-pr-cli/SKILL.md` の「3. 定期実行に載せる」
- 読む: `automation/tests/timer/test_timer_config.py` の `test_load_config_parses_example`、`automation/tests/test_setup.py` — 見本に掛かる検査
- Grep: `github-issue-poll` — 見本を指す文書（`automation/AGENTS.md`・`automation/README.md`）との食い違いの確認

## 触るファイル

### 変更

- `automation/tests/timer/test_timer_cli.py` — 上の 1 テストの中で `os.getuid` を差し替える
- `automation/tests/timer/test_timer_history.py` — `history` のフォルダ名の `?` を、Windows 以外でだけ使う
- `automation/config/timer.example.yaml` — `github-issue-poll` の `command` とコメント

## 決定事項・注意点／落とし穴

| 決定                                                                                                                                                                               | 理由                                                                                                                                                                                                                            |
| ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| macOS 用の 4 件は skip にせず、`os.getuid` を差し替える（Windows には無い属性なので `raising=False`）                                                                              | 確かめているのは CLI のエラー表示で、OS に依存しない。Windows でも動かす価値がある                                                                                                                                              |
| 差し替えは、共通の `macos_cli` フィクスチャでなくテストの中で行う                                                                                                                  | フィクスチャに入れると、POSIX で動く `test_macos_cli_sync_and_list_lifecycle` の UID まで変わる                                                                                                                                 |
| フォルダ名は `#` を全 OS で残し、`?` だけ `os.name` で分ける                                                                                                                       | `?` は Windows のファイル名に使えない。CI の Ubuntu では今までどおり両方を確かめる。テスト独自の OS 分岐は増やさない決まり（`tool-conventions.md`）の例外。`%` に替えれば分岐は要らないが、`?` のエスケープ漏れに気づけなくなる |
| 見本の `github-issue-poll` は 1 件のまま、`command` を「`automation` の絶対パス、`issue`、`poll`、`--config`、YAML の絶対パス」にする。clone の `.venv` で動かす形はコメントに移す | ジョブ名は YAML の中で一意なので、有効な項目を 2 つ並べられない。`automation init` が写す先は別の環境なので、インストールした形を主にする                                                                                       |

- 直し方は、テストの一時コピーで試した（2026-12-28、Windows）。履歴の 8 件と macOS 用の 4 件が全部通った。
- 見本は全ジョブが `enabled: false` でなければならない（テストが検査する）。
- 見本のコメントに、`automation` の場所は `uv tool dir --bin` で分かること、Windows では `automation.exe` になること、macOS と Linux では `gh` などの場所を `extra_path` に書くことを足す。設定の場所の説明は、`~/.config/automation/github-issue.yaml` も含む書き方にする。`timeout_seconds` の説明は残す。

## ルール更新ポイント

なし。テストの OS 依存のルールは、アンブレラの `maintenance/docs/tool-conventions.md` に既にある。`automation/AGENTS.md` と `automation/README.md` の「見本の `github-issue-poll`」の説明は、直した後の見本とも合う。

## 作業単位

- [x] テスト 2 ファイルを直し、`automation/tests` が Windows で全部通る（skip は可）
- [x] 見本を直す

## 進め方

- **実行主体**: メインエージェント。`automation/tests` は全部で約 50 秒かかるので、`timer/` とそれ以外に分けて並列に流す。
