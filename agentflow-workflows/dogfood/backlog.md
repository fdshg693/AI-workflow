# 改善ネタ

上ほど先にやる。ネタの粒度と目標の書き方はスキルの `references/task-ideas.md`。済んだら findings へのリンクを付けて「済」に移す。

## ドッグフーディングで直させるネタ

今は無い。

## agentflow 自身の改善（findings から）

- **agy の途中の発話を、中断した回にも残す** — 応答が終わるまで溜めるので、タイムアウトした回の本文が画面と記録から消える。copilot コアの `emit_partial` と同じく、キャンセル時に溜めた分を 1 回流す（場所は `_flush_pending_tools` を呼んでいる `finally`）
- **claude コアの検索の拒否を、保護ファイルが検索範囲にあるときだけにする** — `protected_hit()` はファイル名と glob だけを比べるので、`config.toml` が作業ディレクトリの外にあっても `**/*` の Glob を拒否する。sonnet の実行で最初の Glob が拒否された（エージェントは直接 Read して続けた）。`path` を基点に範囲を決め、`..` を含む pattern は今のまま止める。範囲の中にある `todo.json` などへの拒否は変えない
- **ツールの結果を実モデルで見る（cursor・copilot・codex・cline）** — 単体テストだけで、実モデルでは未確認。それぞれのコアを次に使う回で `runs show <run_id> --iteration N --events` を見て、結果の行と中身が出ていれば消す。このためだけに走らせなくてよい
- **中断した実行の再開** — `--resume <run_id>` で同じ worktree・todo.json から続ける
- **振り返りの反復** — 実行の最後にエージェント自身に「やりにくかった点」を書かせる（自己申告なので findings の補助として扱う）
- **検証の失敗の扱い** — 今は記録とプロンプトへの注入だけ。止めるか・前進判定に使うかを findings を見て決める。sonnet・terra の 26 実行で出た fail 8 反復は、どれもモデルの誤りではなかった（タスクの順番 4・検査の欠陥 3・不安定なテスト 1。[比較](model-comparison.md)）。fail で止める前に、下の「start で検証を base に流す」を先にやる
- **退役モデルへの解決を警告する** — claude コアはエイリアス `sonnet` を SDK 同梱の Claude Code で解決し、版によっては registry/models.yaml の retired（Sonnet 5 の旧 ID）になる。起動時か `runs show` で、解決後の ID が retired に当たれば警告する。`config.example.toml` は完全な ID（claude-sonnet-5-6 など）で書いているので、エイリアスを使う利用者向け（[findings](findings/20261218T045504Z-todo_runner-f36b.md)、[確認](findings/20261218T052806Z-todo_runner-ced6.md)）
- **Codex に NEXT.md は起動時に無いと伝える** — todo_runner は `prepare` で NEXT.md を消すが、Codex は残っていると見て `apply_patch` の Update・Delete を書き、ほぼ毎反復 2 回失敗してから全文を書き直す。codex コアの `tool_guidance` か todo_runner のプロンプトに「NEXT.md は新しく作る（Add File）」と書く（[findings](findings/20261218T055212Z-todo_runner-2bb1.md)）
- **dogfood.py の start で設定を先に検査する** — 今は `git worktree add` の後に agentflow が設定の不備で止まり、空の worktree の cleanup が要る（同じ findings）
- **`runs show` の VERIFY 列で複数の検証を区別する** — 最後のコマンドの要約しか出ず、pytest を 2 つ流しても片方の件数しか分からない。コマンドの数か合計を出す（[findings](findings/20261218T061005Z-todo_runner-6f57.md)）
- **worktree で作った agent-tooling の生成物の整形がずれる** — `build.py` の `ruff format` は設定を出力先から上へ探すので、アンブレラの外の worktree では `line-length` が既定の 88 になる。直す場所は agent-compat の `build.py`（設定を明示する）。それまでは取り込み時にメインで `generate` を流し直す（[findings](findings/20261218T062347Z-todo_runner-86e5.md)）
- **dogfood.py の start で検証を base に流す** — 起動前から落ちる検証があると、直るまでの反復がすべて fail になり、`verify` は最初の失敗で止まるので後ろの pytest も流れない。worktree を作った直後に 1 回流し、落ちたら知らせる。`--verify` に足した検査自体の欠陥（worktree のパスの違いで必ず落ちる）でも、3 反復すべて fail になり修正の反復が無駄に走った（[findings](findings/20261218T063519Z-todo_runner-64e2.md)、[同](findings/20261218T080051Z-todo_runner-3267.md)）
- **dogfood.py に TS/JS 用の検証プリセットを足す** — worktree には `node_modules` が無く、型検査と `node --test` をそのまま流せない。パッケージを一時フォルダに写し、メインのチェックアウトの `node_modules` をリンクして流せば、worktree を汚さずに検証できた（[findings](findings/20261218T070421Z-todo_runner-4f46.md)）
- **エージェントが失敗した回の NEXT.md の引継ぎを、次の起動に渡す** — `prepare` が `NEXT.md` を空にした後に `agent_failed` で止まると（`--wait` のやり直しを見送って `max_cost`・`max_minutes` で止まったときも）、起動し直した実行に前の引継ぎが渡らない。中身は記録の `iterations/NN/before/` に残る。直すなら、失敗で終わるときに `NEXT.md` が空のままなら `before/` の中身を書き戻す
- **copilot_cli コアが正常終了のときに孫プロセスを残しうる** — `cores/copilot_cli/core.py` は、正常終了ではグループへ `kill_group()` を送らない。コードから分かっただけで、再現は試していない。agy コアの `_close_process` と同じく、終わった後に 1 回送ればよい。先に `testdata/fake_copilot.py` で再現させる
- **`--wait` を本物の利用上限で確かめる** — 単体テストだけで、本物の利用上限では未確認。`--wait` の実行で次に起きたときに `runs show <run_id>` の「やり直し:」の行と、解けた後に同じ反復が続いたことを見て、合っていれば消す。このためだけに走らせなくてよい
- **`RESULT.json` の聞き直しが要るかを数える** — `todo_detail_runner` の `RESULT.json` が不正だと、その反復が無駄になる。2026-12-28 の時点では手元の記録が 3 反復しか無く、判断できなかった。記録が増えたら不正だった回数を数え、多ければ `common/answer.py`（JSON の受け取りと聞き直しの判定）を使って足す
- **`common/loop.py` と `command.py` を分ける** — どちらも 500 行を超え（648 行と 510 行）、解析の `large-file` に出る。`loop.py` は `LoopOptions`・`LoopHooks` と `resolve_loop_options` を、`command.py` は反復用の引数（`add_loop_args` と上限の検査）を別ファイルに移す。動きは変えない。次にどちらかへ選択肢を足すときに、先に行う
- **`--ask` の実行中も PC のスリープを防ぐか決める** — `command.py` の `keep_awake()`（macOS の `caffeinate`）は `--wait` のときだけ呼ぶ。質問を待つ間にスリープすると、期限だけが実時間で進み、サーバーの待ちは止まる（35 分待ちの試行で、21 分のスリープを挟んで失敗した）。足すなら `test_command.py` の「待たない実行では、端末のスリープを変えない」という方針も変えることになる。蓋を閉じたときのスリープは防げない
- **SDK の検査を、実際に使いうるモデルだけにするか決める** — `check_core_dependencies()` は `core_names()` を使うので、`allowed_models` の無い `todo_runner` は、`--model sonnet` でも設定にある codex などの SDK まで求めて止まる。`--ask` と費用の上限の検査は、選ばれうるものだけを返す `usable_components()` を使う。揃えるなら、上限の無いモデルで `ValueError` になることと、`minimal_agent` も同じ検査を使うことに注意する。直したら `agentflow-cli` スキルの「前提条件」の説明も直す
- **ワークフローを SIGKILL したとき、claude の CLI を残さない** — 質問を待つ間に本体を SIGKILL すると、CLI が孤児で残り、答えの後に作業を続けてファイルを書いた（codex は残らなかった）。質問待ちの分は、MCP サーバーが実行のロックで気づいて終わるように返す。質問していないときに残るかは未確認なので、先に再現させる
- **`--ask` をほかのコアに広げる** — 使う見込みのあるコアから 1 つずつ、別のプランにする。質問ツールは stdio の MCP サーバーなので、コアに書くのは渡し方の設定だけ。守ることは [`cores/AGENTS.md`](../../agentflow/src/agentflow/cores/AGENTS.md#契約) の契約。特に、待つ間にモデルが動いて上限を使わないかを実 API で確かめる（codex は設定を足すまで 30 秒ごとに動いた）。MCP を渡せないコアでは、いったん終わらせて答えを添えて呼び直す方式が代案
- **`--ask` の答え方を、使ってみて見直す** — 起動した端末の中で答える入力欄と OS の通知は、別の端末の `asks reply` で足りないと分かったら足す。AskUserQuestion への受け渡し、`asks reply`、1 回の実行で質問が何件も来る場合は、実際の実行では試していない

## 済

haiku（simple 役割）で取った 2026-12-02〜03 の findings 4 件は、結論がモデルの能力に依存し既定の sonnet では参考にならないため削除した。各項目はコミット名で辿る。

- issue-to-pr のプロンプトの境界値テスト — 波括弧・区切り行・長い本文のテストを追加。コミット「test(issue-to-pr): add prompt boundary coverage」
- コミットの件名を短くする — 「先頭のタスク名 ＋ ほか N 件」にして全タスク名を本文に追加。コミット「feat(wrapper): summarize completed tasks in commit subjects」
- automation の README とコードの食い違いを直す — 食い違いは無かった（取り込むコミットなし）
- runs.py の run_id が見つからないときの案内 — 0 件のとき新しい順に 5 件の候補を出す（複数件はもともと出していた）。整えて取り込み。コミット「feat(wrapper): list recent run_ids when runs.py cannot find the given one」
- `--verify` をプロンプトで伝える — 検証コマンドの一覧と「確認だけのタスクは作らない」をシステムプロンプトの末尾に足した（todo_runner / todo_detail_runner、`common/verify.py` の `verify_guidance`）。コミット「feat(wrapper): tell the agent in the system prompt that --verify runs checks」。効果は sonnet での再測定待ち
- prepare で止まった理由の記録 — `prepare` が止めた回に `stop.json` を書き、`runs.py show` の表に `stop: all_done` と出す（`--iteration` の文・`--json` にも）。コミット「feat(wrapper): judge completion after each iteration and record why prepare stopped」
- 全完了を検出するのが次の反復の prepare — `run_loop` に `finished` を足し、成功した反復のコミットの後・停滞判定の前に全完了を判定する。上限の回の全完了も `all_done`・exit 0。同じコミット
- 1 反復で done になったタスク数の検査 — 記録の形式は増やさず、`runs.py show` が `before/`・`after/` の `todo.json` から数えて DONE 列に出し、2 以上なら表の下に警告（`--json` は `newly_done`）。過去の実行にも効く。止めるかは数が溜まってから（1 反復で複数 done は haiku での観測で、sonnet では再測定待ち）。コミット「feat(wrapper): show newly done tasks, the last NEXT.md and a verify summary in runs.py show」
- 最終の NEXT.md と検証の要約行を `runs.py show` に出す — 末尾に「最後の NEXT.md」（`after/` を持つ最後の反復、先頭 20 行）、VERIFY 列に `verify.json` の `tail` の最終行（`pass (185 passed, 1 skipped in 8.75s)`）。同じコミット
- `runs show` の TURNS と `max_turns` の単位の違いを示す — TURNS を USED に替え、コアの上限が数えている単位で上限と並べた（`24/80 steps`）。claude は単位が違うので値だけ（[findings](findings/20261218T075024Z-todo_runner-f5ce.md)）。コミット「feat(agentflow): show usage against limits, token split and tool failures in runs show」
- `runs show` のトークンをキャッシュの読み取りと分けて出す — 新規の入力・キャッシュの読み取り・出力にそろえて、冒頭の合計と `--iteration` に出した（[比較](model-comparison.md)）。同じコミット
- todo_runner と todo_detail_runner の `run()` の引数を dataclass にまとめる — 起動する人が選ぶものを `LoopOptions`、ワークフローが渡す処理を `LoopHooks` にまとめた。選択肢を足すときに直すのは `command.py`・`LoopOptions`・使う処理の 3 か所（[findings](findings/20261218T072903Z-todo_runner-31b5.md)）。コミット「refactor(agentflow): group run_loop arguments into LoopOptions and LoopHooks」
- `common/loop.py` の `_iterate` を分割する — 状態を持つ内部クラス `_Loop` とメソッドに分けた。終わり方ごとの検査（`test_loop_endings.py`）を先に作り、前後で同じことを確かめた。コミット「refactor(agentflow): split the loop body into a stateful _Loop class」
- ワークフロー全体のコスト上限 — `--max-total-cost-usd`（claude だけ）と `--max-total-minutes`（全コア）を足した。次の反復を始める前に判定し、`max_cost`・`max_minutes` で止める。コミット「feat(agentflow): stop a loop at a total cost or time limit」
- `--ask` を Windows で確かめる — 承認（[1 件目](findings/20261228T112424Z-plan_runner-b7a9.md)）に続き、エージェントが質問ツールで聞く場合も動いた（[2 件目](findings/20261228T122553Z-plan_runner-2b65.md)）。直すものは無かった（取り込むコミットなし）
