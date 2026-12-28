"""役ごとの答えの形（JSON Schema）。"""

from __future__ import annotations

from typing import Any

from .stage import Kind

_TEXT = {"type": "string"}


def _object(**properties: Any) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def _answer(*outcomes: str, **properties: Any) -> dict[str, Any]:
    return _object(
        outcome={"type": "string", "enum": list(outcomes)},
        summary={
            **_TEXT,
            "description": "したことの要約。blocked などでは、その理由と、進めるのに要るもの",
        },
        impact={**_TEXT, "description": "後のステップや次の役が知るべきこと。無ければ空"},
        **properties,
    )


_REPORT = {
    "plan": {**_TEXT, "description": "プランのパス（作業ディレクトリからの相対パス）"},
    "decisions": {**_TEXT, "description": "主な決定事項と理由（Markdown の箇条書き）"},
    "gaps": {**_TEXT, "description": "依頼との差（広げた・外した・解釈した点）。無ければ「なし」"},
    "risks": {**_TEXT, "description": "残るリスク。無ければ「なし」"},
}
_FINDINGS = _answer(
    "done",
    "blocked",
    findings={
        "type": "array",
        "items": _object(
            severity={"type": "string", "enum": ["critical", "minor"]},
            text={**_TEXT, "description": "どこが・なぜ問題で、どう直すか"},
        ),
    },
)
_PROPOSE = _answer(
    "done",
    "blocked",
    candidates={
        "type": "array",
        "items": _object(title=_TEXT, effect=_TEXT, effort=_TEXT, evidence=_TEXT),
    },
    chosen={**_TEXT, "description": "選ばれた題材。次の役がそのままプランを書けるだけの内容にする"},
)
_EXECUTE = _answer(
    "done",
    "blocked",
    "replan",
    umbrella_commits={
        "type": "array",
        "items": _TEXT,
        "description": "親リポジトリに作ったコミットのハッシュ。無ければ空",
    },
)

SCHEMAS: dict[Kind, dict[str, Any]] = {
    "propose": _PROPOSE,
    "draft": _answer("done", "blocked", "undecided", **_REPORT),
    "revise": _answer("done", "blocked", **_REPORT),
    "replan": _answer("done", "blocked", **_REPORT),
    "review_plan": _FINDINGS,
    "review_diff": _FINDINGS,
    "unit": _EXECUTE,
    "fix_verify": _EXECUTE,
    "fix_findings": _EXECUTE,
    "report": _answer("done", "blocked"),
    "delete": _answer("done", "blocked"),
}
