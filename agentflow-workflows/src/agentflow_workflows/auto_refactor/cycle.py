"""候補 1 件の処理: 仕様 → 守りの確認とテストの追加 → 変更 → ゲート → レビュー → コミット。

採否はここでだけ決める。採用しなかったときの巻き戻しは、呼び出し側（campaign）がする。
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass

from agentflow_workflows.auto_refactor import checks, measure
from agentflow_workflows.auto_refactor.agents import Agents, CycleFailed
from agentflow_workflows.auto_refactor.config import GateConfig, Scope, Spec, is_test_path
from agentflow_workflows.auto_refactor.gate import CheckResult, Gate, GateResult, Protection
from agentflow_workflows.auto_refactor.plan import (
    FollowUp,
    Plan,
    Review,
    commit_message,
    direct_uses,
    follow_up,
    parse_plan,
    parse_review,
)
from agentflow_workflows.auto_refactor.proc import ProcError, run
from agentflow_workflows.auto_refactor.state import (
    ADOPTED,
    SKIPPED,
    Cycle,
    Store,
    write_atomic,
    write_json,
)
from agentflow_workflows.auto_refactor.workspace import Workspace

MAX_DIFF = 120_000  # これより長い差分は、1 回のレビューで確かめられない
MAX_RULES = 12_000
SURVIVOR = "見逃された不具合: "  # gate.py が、残った不具合ごとに付ける
NEAR_LIMIT = 0.85  # 行数の上限のこの割合から、仕様を書く役に知らせる


def section(title: str, body: str) -> str:
    return f"## {title}\n\n{body.strip()}\n"


def material(name: str, text: str) -> str:
    """リポジトリの内容。指示ではなく資料だと分かるように囲む。"""
    return f'<material name="{name}">\n{text.rstrip()}\n</material>'


def as_json(data: object) -> str:
    return json.dumps(data, ensure_ascii=False, indent=1)


def rules_for(ws: Workspace, repo: str, paths: list[str]) -> str:
    """対象に最も近い AGENTS.md。claude コアは CLAUDE.md を読まないので、プロンプトに入れる。"""
    found: dict[str, str] = {}
    top = ws.repo_dir(repo).resolve()
    for path in paths:
        folder = (ws.root / path).parent
        while folder.resolve().is_relative_to(top):
            file = folder / "AGENTS.md"
            if file.is_file():
                name = file.relative_to(ws.root).as_posix()
                found[name] = file.read_text(encoding="utf-8")[:MAX_RULES]
                break
            folder = folder.parent
    return "\n\n".join(material(name, text) for name, text in found.items()) or "（なし）"


def copies_in(copies: measure.Ranges, package: str) -> str:
    """パッケージの中の意図的な複製の範囲を、プロンプトに載せる形にする。"""
    lines = [
        f"- `{path}`: {', '.join(f'{first}-{last} 行' for first, last in sorted(set(ranges)))}"
        for path, ranges in sorted(copies.items())
        if path.startswith(f"{package}/")
    ]
    return "\n".join(lines) or "（なし）"


@dataclass
class Runner:
    ws: Workspace
    scope: Scope
    gate: GateConfig
    agents: Agents
    store: Store
    campaign: str

    def run(self, cycle: Cycle) -> None:
        """cycle に結果を書く。破棄するときは CycleFailed を投げる。"""
        candidate = cycle.candidate
        self._write(cycle, "candidate.json", candidate)
        plan = self._plan(cycle)
        self._write(cycle, "spec.json", asdict(plan))
        if plan.decision != "do":
            cycle.outcome, cycle.reason = SKIPPED, plan.reason
            if plan.decision == "bug":
                cycle.reason = f"不具合の修正になる: {plan.reason}"
            return
        cycle.title = plan.subject
        tests_diff, protection = self._protect(cycle, plan)
        diff, gate, review, notes = self._refactor(cycle, plan, tests_diff, protection)
        cycle.commits.append(self._commit(cycle, plan, "refactor"))
        cycle.metrics = gate.check("metrics").details
        cycle.outcome, cycle.reason = ADOPTED, review.summary
        cycle.evidence = {"claim": [plan.claim], **review.evidence}
        cycle.attention += [
            f"{i['path']}:{i['line']} {i['what']}"
            for i in review.issues
            if i["severity"] == "minor"
        ]
        if missed := [n.removeprefix(SURVIVOR) for n in notes if n.startswith(SURVIVOR)]:
            cycle.attention.append(
                f"テストが見逃した不具合 {len(missed)} 個（行番号は変更前のコードのもの）: "
                f"{_places(missed)}"
            )
        answers = {check["item"]: check["why"] for check in review.checks}
        cycle.checks = [
            {"note": note, "why": answers[number]}
            for number, note in enumerate(notes, 1)
            if not note.startswith(SURVIVOR)
        ]
        if tests_diff:
            cycle.attention.append("先にテストを足している")
        if len(diff.splitlines()) > 400:
            cycle.attention.append(f"差分が大きい（{len(diff.splitlines())} 行）")

    # --- 仕様 ---
    def _plan(self, cycle: Cycle) -> Plan:
        candidate = cycle.candidate
        shown = {k: v for k, v in candidate.items() if k not in ("score", "targets")}
        paths = [anchor["path"] for anchor in candidate["anchors"]]
        copies = measure.copy_ranges(measure.measure(self.ws, self.gate))
        prompt = "\n".join(
            [
                section("候補", material("candidate", as_json(shown))),
                section("行数の上限", self._line_limits(cycle.candidate["package"], paths)),
                section("新しい関数の上限", self._function_limits()),
                section("意図的な複製の範囲", copies_in(copies, candidate["package"])),
                section("近くの規約", rules_for(self.ws, cycle.repo, paths)),
            ]
        )
        return self.agents.ask(
            "spec",
            prompt,
            cycle.calls,
            lambda raw: parse_plan(self.ws, self.scope, candidate, raw, copies),
        )

    def _function_limits(self) -> str:
        gate = self.gate
        return (
            "新しく作る関数がどれか 1 つでも超えると不合格になる。"
            "仕様で変える前から超えている既存の関数の引数は数えない。\n\n"
            f"- 引数: {gate.max_arguments} 個（キーワード専用の引数と `self` も数える）\n"
            f"- 認知的複雑度: {gate.cognitive_threshold}（入れ子が深い分岐ほど重い）\n"
            f"- 循環的複雑度: {gate.max_complexity}\n"
            f"- 分岐: {gate.max_branches}、文: {gate.max_statements}、"
            f"return: {gate.max_returns}"
        )

    def _line_limits(self, package: str, anchors: list[str]) -> str:
        """しきい値に近いファイル。ここで関数を分けると行が増え、「新しい指摘」で落ちる。"""
        limit = self.gate.large_file_lines
        files = {
            f.relative_to(self.ws.root).as_posix() for f in self.ws.root.glob(f"{package}/**/*.py")
        }
        near = []
        for path in sorted({*anchors, *files}):
            count = len((self.ws.read(path) or "").splitlines())
            if (
                limit * NEAR_LIMIT <= count <= limit
                and not is_test_path(path)
                and ".venv" not in path
            ):
                near.append(f"- `{path}`: いま {count} 行")
        if not near:
            return f"（{limit} 行に近いファイルは無い）"
        return f"変更後に {limit} 行を超えると不合格になる。近いもの:\n\n" + "\n".join(near)

    # --- 守り ---
    def _protect(self, cycle: Cycle, plan: Plan) -> tuple[str, Protection | None]:
        """変える関数がテストで守られていなければ、先にテストを足してコミットする。

        足した差分と、合格した守りの結果を返す。変更後のゲートは、この結果を使う。
        """
        dead = {
            t["symbol"].split(".")[-1]
            for t in cycle.candidate.get("targets", [])
            if t["rule"].startswith("unused-")
        }
        functions = tuple(f for f in plan.functions if f.split("::")[1].split(".")[-1] not in dead)
        if not functions:
            return "", None
        spec = Spec("tests", cycle.repo, plan.test_files, guard=functions)
        before = Gate(self.ws, spec, self.scope, self.gate).protection()
        self._write(cycle, "protection.json", asdict(before))
        if before.passed:
            return "", Protection(functions, before)
        if not plan.test_files:
            raise CycleFailed(
                f"テストの守りが足りず、足す先も無い: {'; '.join(before.problems[:3])}"
            )
        problems = _describe([before])
        # 前からある使い方は、仕様の test_rewrites で直せると確かめてある。
        known = set(direct_uses(self.ws, list(plan.test_files), plan.removed))
        for attempt in (1, 2):
            prompt = "\n".join(
                [
                    section("守りたい関数", "\n".join(f"- {f}" for f in functions)),
                    section("書いてよいファイル", "\n".join(f"- {f}" for f in plan.test_files)),
                    section("リファクタで消える関数", _bullets(plan.removed) or "（なし）"),
                    section("いま足りないこと", problems),
                    section("変えたあとも保つ振る舞い", _bullets(plan.behaviors_to_keep)),
                    section(
                        "近くの規約",
                        rules_for(self.ws, cycle.repo, [*plan.test_files, *plan.files]),
                    ),
                ]
            )
            answer = self.agents.call("test", prompt, cycle.calls, writable=plan.test_files)
            checks.format_changed(self.ws, cycle.repo)
            uses = direct_uses(self.ws, list(plan.test_files), plan.removed)
            if uses := [use for use in uses if use not in known]:
                result = GateResult(
                    [
                        CheckResult(
                            "tests", False, [f"消える関数を直接使っている: {u}" for u in uses]
                        )
                    ],
                    ["以降"],
                )
            else:
                result = Gate(self.ws, spec, self.scope, self.gate).run()
            self._write(cycle, f"gate-tests-{attempt}.json", result.to_dict())
            if result.passed:
                diff = self.ws.diff(cycle.repo)
                write_atomic(self.store.cycle_dir(cycle.number) / "tests.patch", diff)
                cycle.commits.append(self._commit(cycle, plan, "test"))
                return diff, Protection(functions, result.check("guard"))
            self._failed(cycle, "足したテスト", attempt, _problems(result), answer)
            problems = _describe(result.checks)
        raise CycleFailed(f"足したテストがゲートを通らない: {result.stopped_by}: {_first(result)}")

    # --- 変更 ---
    def _refactor(
        self, cycle: Cycle, plan: Plan, tests_diff: str, protection: Protection | None
    ) -> tuple[str, GateResult, Review, list[str]]:
        """ゲートとレビューを通るまで。やり直しは、それぞれ 1 回だけ。

        最後に返すのは、採用したレビューに答えさせた確認事項の文。
        """
        spec, retries, attempt = plan.spec(cycle.candidate), {"gate", "review"}, 0
        # レビューの指摘は、その後の手直しがゲートで落ちても持ち越す。
        previous, asked, failed = FollowUp(), "", ""
        while True:
            attempt += 1
            answer = self._edit(cycle, plan, spec, asked + failed)
            result = self._judge(cycle, spec, attempt, protection)
            if not result.passed:
                self._failed(cycle, "変更", attempt, _problems(result), answer)
                if "gate" not in retries:
                    raise CycleFailed(f"ゲートが不合格: {result.stopped_by}: {_first(result)}")
                retries.discard("gate")
                failed = section("機械判定の不合格の理由", _describe(result.checks))
                continue
            failed = ""
            diff = self.ws.diff(cycle.repo, exclude=result.checks[0].details["generated"])
            write_atomic(self.store.cycle_dir(cycle.number) / "diff.patch", diff)
            if len(diff) > MAX_DIFF:
                raise CycleFailed(f"差分が大きすぎてレビューできない（{len(diff)} 文字）")
            review = self.review(cycle, plan, result, diff, tests_diff, previous)
            notes = [*_notes(result), *previous.notes]
            self._write(cycle, f"review-{attempt}.json", asdict(review))
            if review.accepted:
                return diff, result, review, notes
            self._failed(cycle, "レビュー", attempt, review.problems(notes))
            if "review" not in retries:
                raise CycleFailed(f"レビューが不採用: {review.feedback()}")
            retries.discard("review")
            previous = follow_up(self.ws, self.scope, spec, review, notes)
            spec = previous.widen(spec)
            asked = section("レビューの指摘", review.feedback())
            if previous.docs:
                asked += section(
                    "指摘を直すために書いてよい範囲に足した文書（仕様に無くても直す）",
                    _bullets(previous.docs),
                )

    def _edit(self, cycle: Cycle, plan: Plan, spec: Spec, feedback: str) -> str:
        """直す役の最後の答えを返す。レビューには渡さない。"""
        parts = [
            section("仕様", as_json(plan.to_prompt())),
            section("書いてよいファイル", "\n".join(f"- {f}" for f in spec.files)),
        ]
        if cycle.candidate["kind"] == "metric":
            parts.append(section("消す指摘", _bullets(cycle.candidate["findings"])))
        parts.append(section("近くの規約", rules_for(self.ws, cycle.repo, list(plan.files))))
        if feedback:
            self.ws.stage(cycle.repo)
            diff = material("diff", self.ws.diff(cycle.repo)[:MAX_DIFF])
            parts += [section("いまの差分（前回の変更。作業フォルダに入っている）", diff), feedback]
        return self.agents.call("refactor", "\n".join(parts), cycle.calls, writable=spec.files)

    def _failed(
        self, cycle: Cycle, step: str, attempt: int, problems: list[str], answer: str = ""
    ) -> None:
        """途中の不合格を残す。何も変えなかったときは、なぜかが分かるように答えも残す。"""
        kept = "" if self.ws.dirty(cycle.repo) else answer
        cycle.failures.append(
            {"step": step, "attempt": attempt, "problems": problems, "answer": kept}
        )

    def _judge(
        self, cycle: Cycle, spec: Spec, attempt: int, protection: Protection | None
    ) -> GateResult:
        try:
            checks.format_changed(self.ws, cycle.repo)
            self.ws.stage(cycle.repo)
            changed = [change.path for change in self.ws.changes(cycle.repo, "HEAD")]
            checks.regenerate(self.ws, self.scope, changed)
            result = Gate(self.ws, spec, self.scope, self.gate, protection=protection).run()
        except ProcError as exc:
            # 生成のコマンドは、変更後のコードを動かす。落ちたら変更のせいとして直させる。
            result = GateResult(
                [CheckResult("form", False, [f"生成物を作り直せない: {exc}"])], ["以降"]
            )
        self._write(cycle, f"gate-{attempt}.json", result.to_dict())
        return result

    # --- レビュー ---
    def review(
        self,
        cycle: Cycle,
        plan: Plan,
        gate: GateResult,
        diff: str,
        tests_diff: str,
        previous: FollowUp = FollowUp(),
    ) -> Review:
        """previous は前の回のレビューの指摘。直した側の説明は、ここにも入れない。"""
        notes = [*_notes(gate), *previous.notes]
        numbered = "\n".join(f"{i}. {note}" for i, note in enumerate(notes, 1))
        details = gate.check("metrics").details
        metrics = {k: details.get(k) for k in ("before", "after", "fixed", "new")}
        parts = [
            section("仕様", as_json(plan.to_prompt())),
            section("候補", material("candidate", as_json(cycle.candidate))),
            section(
                "機械判定の結果",
                "全検査に合格: "
                + "、".join(check.name for check in gate.checks)
                + "\n\n変えたファイルの指標の前後:\n\n"
                + as_json(metrics),
            ),
            section("確認事項（checks で全部に答える）", numbered or "（なし）"),
        ]
        if previous.hints:
            parts.append(
                section("前の回の軽微な指摘（参考。答えは要らない）", _bullets(previous.hints))
            )
        if previous.docs:
            parts.append(
                section("前の回の指摘を直すために、仕様の範囲に足した文書", _bullets(previous.docs))
            )
        parts.append(section("差分", material("diff", diff)))
        if tests_diff:
            parts.append(
                section("先に足したテストの差分", material("tests", tests_diff[:MAX_DIFF]))
            )
        parts.append(section("近くの規約", rules_for(self.ws, cycle.repo, list(plan.files))))
        return self.agents.ask(
            "review",
            "\n".join(parts),
            cycle.calls,
            lambda raw: parse_review(self.ws, raw, len(notes)),
        )

    # --- 残す ---
    def _commit(self, cycle: Cycle, plan: Plan, kind: str) -> str:
        trailers = {
            "Auto-Refactor-Campaign": self.campaign,
            "Auto-Refactor-Cycle": str(cycle.number),
            "Auto-Refactor-Model": ", ".join(
                dict.fromkeys(call["model"] for call in cycle.calls if call["model"])
            ),
            "Auto-Refactor-Gate": "passed",
        }
        if kind == "refactor":
            trailers["Auto-Refactor-Review"] = "accepted"
            subject, paragraphs = plan.subject, [plan.problem, plan.improvement]
        else:
            names = ", ".join(item.split("::")[1] for item in plan.functions)
            subject = f"cover {names} before refactoring"
            paragraphs = ["The tests pass on the code before the refactoring that follows."]
        message = commit_message(kind, cycle.candidate["package"], subject, paragraphs, trailers)
        problems = commit_problems(self.ws, cycle.repo, message)
        if problems:
            raise CycleFailed(f"コミットの検査が不合格: {problems}")
        return self.ws.commit(cycle.repo, message)

    def _write(self, cycle: Cycle, name: str, data: object) -> None:
        write_json(self.store.cycle_dir(cycle.number) / name, data)


def commit_problems(ws: Workspace, repo: str, message: str) -> str:
    """クローンに Git フックは入れないので、commitlint と secretlint をここで流す。"""
    if (ws.root / "commitlint.config.js").is_file():
        done = run(
            ["pnpm", "exec", "commitlint"], ws.root, env=ws.env(), check=False, stdin=message
        )
        if done.returncode:
            return f"commitlint: {(done.stdout + done.stderr).strip()[-800:]}"
    config = ".secretlintrc.json"
    if (ws.root / config).is_file():
        ws.stage(repo)
        files = [c.path for c in ws.changes(repo, "HEAD") if (ws.root / c.path).is_file()]
        args = ["pnpm", "exec", "secretlint", "--secretlintrc", config, *files]
        done = run(args, ws.root, env=ws.env(), check=False) if files else None
        if done is not None and done.returncode:
            return f"secretlint: {(done.stdout + done.stderr).strip()[-800:]}"
    return ""


def _bullets(items: tuple[str, ...] | list[str]) -> str:
    return "\n".join(f"- {item}" for item in items)


def _notes(gate: GateResult) -> list[str]:
    return [note for check in gate.checks for note in check.review]


def _places(labels: list[str]) -> str:
    """``パス:行 関数 種類`` の並びを、パスを繰り返さずに 1 行にする。"""
    found: dict[str, list[str]] = {}
    for label in labels:
        path, _, rest = label.partition(":")
        found.setdefault(path, []).append(rest)
    return "、".join(f"{path} の {', '.join(rest)}" for path, rest in found.items())


def _problems(gate: GateResult) -> list[str]:
    return [f"{check.name}: {problem}" for check in gate.checks for problem in check.problems]


def _first(gate: GateResult) -> str:
    return "; ".join(p[:300] for check in gate.checks for p in check.problems[:3])


def _describe(results: list[CheckResult]) -> str:
    lines = []
    for check in results:
        lines += [f"- {check.name}: {problem}" for problem in check.problems]
        if check.problems:
            lines += [f"- {check.name}: {note}" for note in check.review]
            lines += [
                f"\n{material(n, log[-3000:])}" for n, log in check.details.get("logs", {}).items()
            ]
    return "\n".join(lines)
