"""役ごとの指示文と、承認の依頼の文。

プランの書き方や進め方のルールは写さない。作業先の `AGENTS.md` から辿らせる（正本を 1 つに保つ）。
例外は `steps` に書ける値（`plan_file.STATES`）と、足りないときの形（`plan_file.SHAPE`）だけ。アプリが解釈する契約なので載せる。
ツール名とスキル名も書かない。
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from .plan_file import SHAPE, STATES, Plan, read_text
from .record import Record
from .stage import Stage

DIFF_LIMIT = 200_000  # 最後のレビューに載せる差分の文字数
OVERVIEW_LIMIT = 6_000  # 承認の依頼に載せる概要の文字数

_COMMON = """\
あなたは、プランを作成から完了まで進めるワークフローの 1 つの役です。作業ディレクトリは「{workdir}」です。
段階を進めるのはアプリで、あなたは今回頼まれた役だけをします。次の段階には進まないでください。
あなたの文脈は今回限りです。次の役に伝えることは、プランのファイルと、最後の答えに書きます。

{rules}
- 概要の frontmatter の steps に書ける値は、{states} だけ。アプリはこの値で進み具合を判断する
- 答えの outcome は、頼まれたことが終わったら done、自分では進められなければ blocked にする
"""
_DEFAULT_RULES = """\
- プランの書き方・進め方は、作業ディレクトリの plans/AGENTS.md と、そこから辿れるガイドに従う。
  無ければ、plans/ にある既存のプランの形に合わせる"""
_NEARBY_RULES = """\
- プランの書き方・進め方は、次のファイルと、そこから辿れるガイドに従う。食い違えば、先に書いたものを優先する
{files}"""
_WRITES = """
## 変更とコミット

- コミットの手順（使うスキルやラッパー・件名・ブランチ）は、作業先の決まりに従う。push はしない
- 自分の作業に関係ない変更は、変更もコミットも退避もしない
- 進めているプランのファイルは、始める前から未コミットでも（下の一覧のフォルダに含まれていても）自分の作業。
  コミットを頼まれた回に、プランの更新と一緒にコミットする
- プランの削除と、プラン本文の承認は、アプリが利用者に確かめる。自分で了承を求めたり、済んだことにしたりしない
- .claude/ の下や .mcp.json などの保護されたファイルは、編集を拒否される。拒否されたら、シェルなど別の手段で
  書こうとしない。書く先のパスと追記する文を質問ツールで渡し、起動した側に書いてもらう。
  書いてもらった変更は自分の作業なので、今回のうちにコミットする。
  答えが無ければ、パスと文をプランの報告事項に残して先へ進む

## 質問

質問ツールで利用者に聞くのは、次のときだけ。

- 目的・利用者・対象外が変わる、課金する実行、外部への書き込み、戻せない操作、本人にしかできない操作
- 保護されたファイルへの追記（上の「変更とコミット」）

聞かずに自分で決めるもの: 読めば分かること、後で直せる実装の細部、「次に進んでよいか」。
"""
_VERIFY = """
## 検証

毎回の終わりに、アプリが次のコマンドを実行する。コミットの前に自分でも実行し、通してから終える。

{commands}
"""
_NOTE = """\
## 起動した側からの補足

プランの本文と食い違えば、この補足を優先する。ただし、承認で利用者が後から答えたこと（削除の了承など）は、補足より優先する。

{note}
"""
_READS = """
ファイルは読むだけで、何も変更しない。
"""

_PROPOSE = """\
依頼は、何を作るかが決まっていません。題材を決めてください。ファイルは変更しません。

1. 作業先を調べ、候補を 3 つほど出す。それぞれに、効果・手間・根拠（どのファイルや記録から分かるか）を付ける
2. 質問ツールで、どれを作るかを利用者に聞く。勧める順に並べ、答えが無いときは一番勧めるもので進める
3. 選ばれた題材を chosen に書く。利用者が自由に答えたら、その内容にする
"""
_DRAFT = """\
依頼を実装するためのプランを書いてください。実装はしません。

- 関係する既存のプランと、変更するコードを先に調べる
- 同じ依頼の書きかけのプランがあれば、それを仕上げる
- レビューは次の役がする。自分でレビューを頼まず、status は planning-breakdown のままにし、コミットもしない
- 小さい依頼なら、単一ファイルのプランにする
"""
_UNDECIDED = """\
- 何を作るかが決まっていない依頼（「新機能を提案して」など）なら、プランを書かずに outcome を undecided にする。
  細部が決まっていないだけなら、自分で決めて書く
"""
_REVIEW_PLAN = """\
実装前のプランを 1 回だけレビューし、指摘を返してください。プランは次のファイルです。

{files}

- 元の依頼とのずれ・抜け。「触るファイル」の不足と誤り（実在するか、漏れが無いか）
- 作業単位が 1 項目 1 コミットで、どこで止めても壊れないか。ステップの順序と依存に矛盾が無いか
- 書かれていないリスク（既存コードとの衝突、競合、破壊的な変更）、ルールの更新の漏れ

実装の前に必ず直すものを critical、直さなくても進められるものを minor にする。無ければ空の配列を返す。
"""
_REVISE = """\
プランを直してください。実装はしません。

- 下の指摘と、利用者が直すように言った内容を反映する。採らない指摘は、理由を decisions に書く
- steps の済んだ・始めたステップの状態は変えず、足したステップだけを todo にする
- status は、全てのステップが todo なら ready、そうでなければ進み具合に合う値（implementing- で始まるもの）にする
- プランの検査があれば通して、プランだけをコミットする
"""
_MISSING_STEPS = """\
## プランに足りないもの

frontmatter に steps が無く、このままでは進められません。本文のステップから書き足してください。
本文やコミットから済んだと分かるステップは done にし、締めのステップは、無ければ足して todo にします。
status は、今回の役への指示に値があれば、下の説明よりそちらに従います。

{shape}
"""
_REPLAN = """\
残りのステップを組み替えてください。実装はしません。目的・利用者・対象外は変えません。

- 済んだステップは変えない。途中まで進んだステップの扱いと、記録の残し方はガイドの「組み替えるとき」に従う
- paused のステップは、中断メモを取り込んで、続けられる状態に戻す
- プランの検査があれば通して、プランだけをコミットする
"""
_UNIT = """\
ステップ「{step}」の作業単位を 1 つだけ進めてください。

1. 概要とこのステップを読む。初めてのステップなら、着手するときの更新をする
2. チェックの付いていない最初の作業単位を実装し、確かめる。途中の変更が残っていれば、続きから進める
3. プランを更新し（チェック、予定と違ったこと、報告事項）、コードと一緒にコミットする
4. それがステップの最後の単位なら、ステップ全体の差分を見直して直し、done にしてコミットする。
   親リポジトリのポインタの更新など、ステップの完了時にすることもここで行う

- 作業単位の無いプラン（単一ファイルなど）では、このステップを最後まで進める
- ガイドの「途中で止めるとき」の目安に当たったら、中断メモを書いて paused にし、outcome を replan にする。
  利用者には聞かず、理由を summary に書く。続け方は次の役が決める
- 外部を待つ・利用者にしかできないなどで進められなければ、同じく paused にして blocked にする。
  下の「止まっているステップ」に依存していて始められないときは、何も変えずに blocked にする
- 親リポジトリのポインタの更新が、ほかの人の未コミットの変更で止まったら、報告事項に書いて先へ進む。
  これだけを理由に paused にしない。前のステップで更新できていなければ、ここで試し直す
- 親リポジトリに作ったコミットは、ハッシュを umbrella_commits に書く
"""
_FIX_VERIFY = """\
検証が失敗しています。通るように直してコミットしてください。プランの次の作業には進みません。
検証を弱めたり、対象から外したりしません。
"""
_REVIEW_DIFF = """\
プランの実装が終わりました。全体の差分をレビューし、指摘を返してください。

- 不具合、テストの不足、プランや依頼との食い違い、関係ないファイルやデバッグ用コードの混入、文書の更新漏れ
- 差分だけで判断せず、要る所は周りのコードも読む

直さないと困るものを critical、直したほうがよい程度のものを minor にする。無ければ空の配列を返す。
"""
_FIX_FINDINGS = """\
実装の全体のレビューで、下の指摘が出ました。直して、確かめて、コミットしてください。
採らない指摘は、理由をプランの報告事項に書きます。
"""
_REPORT = """\
プランの最後のステップを進めてください。プランの削除はしません。

1. 報告事項の全項目の行き先を決め、別のプランやルールに移すものは移す
2. 完了記録を書く。{adopted}
3. 最後のステップを paused にしてコミットする（返事を待つ状態）。スレッドに所属するプランなら done にする
4. 利用者への報告を summary に書く。できたこと、知っておくべきこと、別のプランに移したこと、していないこと

- 親リポジトリのポインタの更新などが残っていれば、ここで試し直す。それでもできなければ、質問ツールで聞く
- 利用者が「残す」と言っていれば、最後のステップを done にし、残す理由を完了記録に書く
"""
_ADOPTED = "途中から引き取ったプランなので、{commit} より前の変更は最後のレビューで見ていないと書く"
_DELETE = """\
利用者が、このプランの削除を了承しました。ほかのファイルからの参照を外し、プラン（フォルダ方式ならフォルダ一式）を
削除して、コミットしてください。
"""


def system_prompt(
    stage: Stage, workdir: Path, guidance: str, verify: Sequence[str], rules: Sequence[str] = ()
) -> str:
    """guidance は、読むだけの役にだけ足す（ほかの役は、普段と同じ道具を持つ）。

    rules は、プランの近くにある AGENTS.md（近い順）。無ければ plans/AGENTS.md を案内する。
    """
    files = "\n".join(f"  - {name}" for name in rules)
    text = _COMMON.format(
        workdir=workdir,
        rules=_NEARBY_RULES.format(files=files) if rules else _DEFAULT_RULES,
        states=" / ".join(STATES),
    )
    if stage.component == "review":
        return f"{text}{_READS}{guidance}\n"
    text += _WRITES
    if stage.component == "execute" and verify:
        text += _VERIFY.format(commands="\n".join(f"- `{command}`" for command in verify))
    return text


def prompt(
    stage: Stage, record: Record, plan: Plan | None, *, dirty: Sequence[str], diff: str
) -> str:
    """今回の役への指示。dirty は、最初の起動の後に増えた未コミットの変更。"""
    parts = [_task(stage, record, plan)]
    if record.request:
        parts.append(f"## 元の依頼\n\n{record.request}")
    if record.topic:
        parts.append(f"## 決まった題材\n\n{record.topic}")
    if record.note:
        parts.append(_NOTE.format(note=record.note))
    if plan is not None:
        parts.append(f"## プラン\n\n{plan.path}\n\n{plan.format_steps()}")
        if stage.component == "write" and not plan.steps:
            parts.append(_MISSING_STEPS.format(shape=SHAPE))
    if stage.kind in ("revise", "fix_findings") and record.findings:
        lines = [f"- [{f['severity']}] {f['text']}" for f in record.findings]
        parts.append("## レビューの指摘\n\n" + "\n".join(lines))
    if stage.kind in ("revise", "report") and record.revision:
        parts.append(f"## 利用者が直すように言った内容\n\n{record.revision}")
    if stage.kind == "replan":
        parts.append(f"## 組み替える理由\n\n{record.replan}")
    if stage.component == "execute":
        if record.blocked:
            lines = [f"- {step}: {reason}" for step, reason in record.blocked.items()]
            parts.append("## 止まっているステップ\n\n" + "\n".join(lines))
        if record.guidance:
            parts.append(f"## 止まったステップについての利用者の指示\n\n{record.guidance}")
    if stage.kind == "review_diff":
        parts.append(_diff_section(diff))
    elif stage.component != "review":
        parts += _dirty_sections(record, dirty)
    if record.handoff:
        parts.append(f"## 前の役からの引継ぎ\n\n{record.handoff}")
    return "\n\n".join(part.strip() for part in parts) + "\n"


def _task(stage: Stage, record: Record, plan: Plan | None) -> str:
    if stage.kind == "draft":
        return _DRAFT + ("" if record.topic or plan is not None else _UNDECIDED)
    if stage.kind == "review_plan":
        assert plan is not None
        files = sorted(plan.path.parent.glob("*.md")) if plan.is_folder else [plan.path]
        return _REVIEW_PLAN.format(files="\n".join(f"- {file}" for file in files))
    if stage.kind == "unit":
        return _UNIT.format(step=stage.step)
    if stage.kind == "report":
        commit = record.start_commit[:8]
        return _REPORT.format(adopted=_ADOPTED.format(commit=commit) if record.adopted else "")
    return {
        "propose": _PROPOSE,
        "revise": _REVISE,
        "replan": _REPLAN,
        "fix_verify": _FIX_VERIFY,
        "review_diff": _REVIEW_DIFF,
        "fix_findings": _FIX_FINDINGS,
        "delete": _DELETE,
    }[stage.kind]


def _dirty_sections(record: Record, dirty: Sequence[str]) -> list[str]:
    parts = []
    if record.preexisting:
        parts.append(
            "## 始める前からあった未コミットの変更（ほかの人のもの。触らない）\n\n"
            + "\n".join(f"- {name}" for name in record.preexisting)
        )
    if dirty:
        parts.append(
            "## 始めた後に増えた未コミットの変更\n\n前の回の途中の作業か、ほかの人の変更です。"
            "プランの「触るファイル」と照らして判断し、分からなければ質問してください。\n\n"
            + "\n".join(f"- {name}" for name in dirty)
        )
    return parts


def _diff_section(diff: str) -> str:
    if not diff.strip():
        return "## 差分\n\n（コミットされた差分はありません）"
    note = ""
    if len(diff) > DIFF_LIMIT:
        names = [line for line in diff.split("\n") if line.startswith("diff --git ")]
        note = (
            f"長いので、先頭の {DIFF_LIMIT} 文字だけを載せます。残りは、次の一覧のファイルを直接読んでください。\n\n"
            + "\n".join(names)
            + "\n\n"
        )
    return f"## 差分\n\n{note}{diff[:DIFF_LIMIT]}"


# --- 承認の依頼 ---


def with_note(context: str, record: Record) -> str:
    """承認の依頼に、起動した側の補足を足す。概要が長くても見落とさないように、先頭に置く。"""
    if not record.note:
        return context
    return f"### 起動した側からの補足（--note）\n\n{record.note}\n\n---\n\n{context}"


def plan_approval(plan: Plan, record: Record) -> str:
    report = record.plan_report
    parts = [f"- 場所: {plan.location}", f"- ステップ:\n{plan.format_steps()}"]
    if record.request:
        parts.append(f"- 依頼: {record.request}")
    if record.adopted:
        parts.append("- 途中から引き取ったプラン。承認すると、続きの実装を始める")
    if not plan.ends_with_wrap_up:
        parts.append(
            f"- 注意: 最後のステップ「{plan.last_step}」は、締め（報告と後片付け）として扱うので実装されない。"
            "実装するものなら、「直す」で締めのステップを足させる"
        )
    text = "\n".join(parts)
    if report:
        return (
            f"{text}\n\n### 決定事項\n\n{report['decisions']}\n\n### 依頼との差\n\n{report['gaps']}"
            f"\n\n### 残るリスク\n\n{report['risks']}"
        )
    overview = read_text(plan.path)
    cut = "\n\n（以下省略）" if len(overview) > OVERVIEW_LIMIT else ""
    return f"{text}\n\n### プランの概要\n\n{overview[:OVERVIEW_LIMIT]}{cut}"


def blocked_context(record: Record) -> str:
    lines = "\n".join(f"- {step}: {reason}" for step, reason in record.blocked.items())
    return (
        f"ほかに進められるステップが無くなりました。\n\n{lines}\n\n"
        "「承認」: 止まった理由は解消した。もう一度試す\n"
        "「直す」: 進め方を文章で指示する\n"
        "「やめる」: ここで終わる（起動し直すと、もう一度聞く）"
    )


def delete_context(plan: Plan, record: Record) -> str:
    return (
        f"実装が終わりました。\n\n{record.final_report}\n\n- プラン: {plan.location}\n\n"
        "「承認」: プランを削除してコミットする（履歴には残る）\n"
        "「直す」: 直す内容を書く。プランを残すなら「残す」と、その理由を書く\n"
        "「やめる」: 何もせずに終わる"
    )
