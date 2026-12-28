---
type: Plan Step
---

# Step 5: WSL の systemd から起動して確かめる

## やること

この Windows 端末の WSL（Ubuntu 24.04）で、systemd のタイマーから起動したジョブについて、起動元の記録、`extra_path`、`issue-to-pr` の PR の作成を順に確かめる。

着手の条件: `main` へのマージの後に、WSL の clone（アンブレラと `workflow/`）と、その `.venv` が更新されていること。2026-12-28 の時点の WSL の clone には、履歴も `extra_path` も無い。更新はユーザーに頼むか、了承を得てから行う。

## 調査観点

**1. 起動元の記録（課金なし）**

- 再同期した後、`.service` に `AUTOMATION_TIMER_SCHEDULED` があり、スケジューラーからの回が「スケジューラー」、手動の回が「手動」と出るか

**2. `extra_path`（課金なし）**

- `/usr/bin` に無いコマンドで確かめる。WSL では `uv` が mise の shims のフォルダにだけある
- `extra_path` にそのフォルダを書くと、`command` の先頭に `uv` とだけ書いたジョブと、子プロセスが `uv` を呼ぶジョブの両方が成功するか
- `extra_path` を外すと失敗するか。再同期せずに効くか

**3. スケジューラーからの PR の作成（課金あり）**

- 時刻トリガー → `automation issue poll` → `issue-to-pr` と進み、PR と ISSUE のコメントができるか
- PR の本文とコメントが、Step 2 で直した形になっているか
- WSL では `gh`・`docker`・`git` が `/usr/bin` にあるので、ここでは `extra_path` の効果は分からない。効果は 2 で確かめる

守ること:

- **確認の間は、`wsl.exe` のセッションを 1 つ開いたままにする。** systemd のタイマーは WSL を起こし続けず、Windows から起動したプロセスが全部終わると既定 15 秒で止まる。短い `wsl.exe` を打って外で待つと、`interval` の回が来ない。3 では課金の途中で止まる恐れがあるので必須。終わったら閉じる。
- **WSL には `agent-log-archive-upload` が登録済み（毎日 14:00）。** `sync` に使うのは、その登録元の `workflow/automation/config/timer.yaml` だけにし、確認用のジョブをそこに書き足す。別の YAML で `sync` すると、この登録が消える。`extra_path` は全ジョブに効くので、確認の間だけ書く。
- 書き換える前に `timer.yaml` の控えを取る。`sync` のたびに `--dry-run` を見せて了承を得る。最初の `--dry-run` には `agent-log-archive-upload` の「更新」も出る。起動元を見分ける環境変数が登録に加わるためで、正常。
- `agent-log-archive-upload` は、macOS では `agent-logs-push` に替わり、旧スクリプトは `infra` から消えている。WSL の clone を更新すると失敗し始める恐れがあるので、着手するときにユーザーに知らせ、替えるかを聞く。
- 3 は、対象のリポジトリと ISSUE、費用の上限、GitHub に残るものを見せて、了承を得てから始める。テスト用の非公開リポジトリ `issue-to-pr-trial` を使う。
- 3 の前提（コマンドのインストール、設定、API キー、clone、push の資格情報、`claude-docker:local` イメージ）は `issue-to-pr-cli` スキルの順に確かめる。2026-12-28 の時点で、WSL にはコマンドも設定も無い。`git push` の資格情報が端末の画面を必要としないことも、先に確かめる（Git は `/usr/bin/gh` の資格情報を使う設定なので、動く見込み）。
- 3 の route には対象の ISSUE だけが当たるようにし、`max_issues_per_cycle` は 1 にする。`timer history` に 1 件目の終了が出たら、すぐにジョブを無効にして `sync` する。実行中に無効にすると、`sync` が処理を途中で止める。Windows での実績は 1 件 $0.03 以下。
- 終わったら、`timer.yaml` から確認用のジョブと `extra_path` を消して `sync` し、残る登録が元のジョブだけであることを確かめる。

## 調査結果

2026-12-29、WSL の clone を `main`（アンブレラ `9b04b23`、`workflow` `85029ed`）に更新して確認した。Ubuntu 24.04.4、systemd 255。3 つとも期待どおり。

- **1**: `.service` に `AUTOMATION_TIMER_SCHEDULED=1` が入り、systemd からの回は「スケジューラー」、手動の回は「手動」と出た。
- **2**: `extra_path` に mise の shims を書くと、`uv` を直接呼ぶジョブも子プロセスから呼ぶジョブも成功した。消すと、再同期せずに次の回から両方失敗した。
- **3**: `issue-to-pr-trial` の ISSUE #2 から PR #5 とコメントができた（haiku、$0.0014）。PR の本文と「作業ブランチ」の行は Step 2 の形だった。
- 登録と `timer.yaml` は元に戻し、一時ファイルと API キーの写しは消した。PR #5 とブランチ `issue-agent/issue-2`、`timer-history` の確認用ジョブの記録は残っている。

実行中に判明した変更: 調査観点の「WSL では `gh` が `/usr/bin` にあるので `extra_path` の効果は分からない」は外れた。`/usr/bin/gh` は 2.45 で、`automation issue` が使う `gh api --slurp`（2.48 以上）が無く失敗した。新しい `gh` を一時フォルダに置き、`extra_path` で渡した。条件は `automation/README.md` の「ISSUE トリガー」に書いた。

## 作業単位

- [x] 1 と 2 を確かめ、`automation/README.md` の「Linux（WSL）での確認項目」に結果を足す
- [x] 3 を確かめ、同じ節に結果を足す

## 進め方

- **実行主体**: メインエージェントが Windows から `wsl.exe` で操作する。3 の了承が得られなければ、1 と 2 だけで終え、3 は報告事項に残す。
