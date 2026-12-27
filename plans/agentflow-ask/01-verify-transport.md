---
type: Plan Step
---

# Step 1: 質問ツールの渡し方を実 API で確かめる

## やること

答えを遅らせて返すだけの使い捨ての MCP サーバーを作り、claude・codex の SDK に今のコアと同じ権限の設定で渡して、ツールが見えること・承認で止まらないこと・長く待てることを確かめる。リポジトリのコードは変えない。

## 調査観点

文書とソースで分かっていること（2026-12-28。[Claude Code の MCP](https://code.claude.com/docs/en/mcp)、[Codex の設定](https://developers.openai.com/codex/config-reference)）:

- Claude Code の stdio サーバーは、応答も進捗も無いまま 30 分たつと呼び出しが失敗する。サーバーごとの `timeout`（ミリ秒）で延ばせる。MCP のツールは既定で後から検索して読み込む扱いになり、サーバーの `alwaysLoad` で最初から見せられる。
- Codex の MCP ツールは既定で 60 秒で打ち切られる。`mcp_servers.<id>.tool_timeout_sec` で延ばせる。承認は `default_tools_approval_mode`、起動を待つ時間は `startup_timeout_sec`・`mcp_optional_startup_grace_ms`。

確かめること:

**両方のコア**

- 今のコアの設定（claude は `tools=` の列挙と `setting_sources=[]`、codex は `approval_mode = deny_all`）のまま、ツールが見えて呼べるか。
- 待った後の答えが、ツールの結果として同じセッションに届くか。
- 待っている間に呼び出しを取り消すと、MCP サーバーのプロセスが残らないか。

**claude**

- `timeout` を付ければ、30 分を超えて待てるか（35 分で 1 回）。
- 待った後の費用。キャッシュが切れて入力が読み直しになる分を見る。

**codex**

- `tool_timeout_sec` を付ければ、60 秒を超えて待てるか（2 分で 1 回）。
- MCP サーバーが、サンドボックスの外（ログディレクトリ）に書けるか。
- `thread_start(config=)` で渡した `mcp_servers` が効くか。最初のターンからツールが見えるか。

## 調査結果

どちらのコアも、権限を緩めずに呼べて、35 分待った後の答えが同じセッションに届いた。このまま Step 2 に進める。試行の一覧と参照 URL は [progress](progress/01-transport-results.md)。

- **claude**: MCP のツールを `allowed_tools` に足し、サーバーに `timeout` を付ければよい。40 分待った後も入力はキャッシュから読まれ、費用は増えなかった（有効期間は 1 時間）。
- **codex**: `default_tools_approval_mode = "approve"` と `tool_timeout_sec` に加え、`features.code_mode.direct_only_tool_namespaces` が要る。無いと、待っている間も 30 秒ごとにモデルが動き、7 分 40 秒で `max_items` に達した。
- **プロセス**: 取り消しではどちらも残らない。本体を SIGKILL すると、claude だけは CLI とサーバーが残り、答えが返ると作業を続ける。
- **スリープ**: Mac がスリープすると、Claude Code の上限は進み、Python の待ちは止まる。期限は実時間で持つ必要がある。

止める目安: どちらかのコアで、権限を緩めないと呼べない、または待てないと分かったら、Step 2 に進まずにユーザーへ報告する。代案は、質問を書いて一度終わり、答えを添えて新しいセッションで呼び直す方式。

## 作業単位

- [x] claude と codex で確かめ、要約をこのファイルに書き、Step 2 に反映する

## 進め方

- **実行主体**: メインエージェント。モデルは安いもの（claude は haiku、codex は手元のカタログの軽いもの）を使い、費用は合計 $1 未満の見込み。codex は専用 home でのログインが要るので、無ければユーザーに頼む。
- サーバーと呼び出しのスクリプトは一時フォルダに置き、コミットしない。
