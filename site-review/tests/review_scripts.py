"""評価のテストで使う、偽の AI の台本と、小さなサイト。"""

import json
import re

from agentflow.common.fake_core import FakeCore, FakeStep
from agentflow.common.interface import AgentResult, CoreCapabilities
from agentflow.common.registry import Registry
from site_review import settings
from site_review.settings import load_settings

BASE = "http://localhost:1"
CONFIG = """
[models]
default = "m"
[models.m]
core = "fake"
id = "fake-model"
note = "テスト"
[workflows.site_review]
max_cost_usd = {cost}
max_minutes = 10
max_goals = 3
max_steps = 4
max_design_pages = 4
"""
ROLE = """
[workflows.site_review.components.{role}]
limits.timeout_seconds = 5
limits.fake = {{ max_budget_usd = 0.5 }}
"""


def answer(data, cost=0.1, **result):
    text = f"考えた。\n\n```json\n{json.dumps(data, ensure_ascii=False)}\n```\n"
    kwargs = {"status": "success", "text": text, "cost_usd": cost, "model": "real"} | result
    return FakeStep(result=AgentResult(**kwargs))


def goals(*success, goal="商品の値段を知りたい"):
    item = {"visitor": "初めて来た人", "goal": goal, "success": list(success), "why": "ある"}
    return answer({"goals": [item]})


def step(action, link=None, confusion=None):
    return answer(
        {"action": action, "link": link, "reason": "理由", "expected": "", "confusion": confusion}
    )


def looked(*findings, good=()):
    return answer({"findings": list(findings), "good": list(good)})


def finding(page="001", **values):
    return {
        "page": page,
        "image": f"{page}-desktop-1.jpg",
        "top": 10,
        "bottom": 20,
        "quote": "",
        "problem": "見出しが無い",
        "who": "初めて来た人が、開いた直後に",
        "fix": "見出しを足す",
        "severity": "low",
    } | values


def checked(change=lambda data: data):
    """確かめる役の台本。既定では、task.md の指摘を全部そのまま残す。"""
    step = FakeStep()

    def act(request):
        text = (request.workdir / "task.md").read_text(encoding="utf-8")
        found = re.findall(
            r"^## 指摘 (\d+)（(.+?)、(\w+)）\n\n- 画面: .+?根拠: `(.+?)`.*?\n- 画面の種類: \d+\n- 問題: (.*)",
            text,
            re.M,
        )
        items = [
            {"from": [int(no)], "image": image, "top": None, "bottom": None, "severity": severity}
            | {"problem": problem, "who": "人", "fix": "直す"}
            for no, _, severity, image, problem in found
        ]
        asked = re.findall(r"^## (K\d+)（[^#]*?残っているかを確かめる", text, re.M)
        known = [{"id": id_, "state": "there", "reason": "写っている"} for id_ in asked]
        step.result = answer(change({"findings": items, "dropped": [], "known": known})).result

    step.action = act
    return step


class ScriptedCore(FakeCore):
    """文章を見比べる役は、``compared`` の台本が無ければ「食い違い無し」と答える。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.compared = []
        self.compare_requests = []

    async def run(self, request):
        if not request.workdir.name.endswith("-compare"):
            return await super().run(request)
        self.compare_requests.append(request)
        return self.compared.pop(0).result if self.compared else looked().result


def fake_settings(tmp_path, steps, cost=3, read_scope=True):
    core = ScriptedCore(
        steps,
        limit_keys={"max_budget_usd": "float"},
        capabilities=CoreCapabilities(
            can_disable_shell=True,
            protection="pre-deny",
            system_prompt="native",
            read_scope=read_scope,
        ),
    )
    path = tmp_path / "config.toml"
    text = CONFIG.format(cost=cost) + "".join(ROLE.format(role=r) for r in settings.ROLES)
    path.write_text(text, encoding="utf-8")
    return core, load_settings(path, Registry(modules={}, cores={"fake": core}))


def link(path, text, **values):
    return {"url": f"{BASE}{path}", "text": text, "box": [0, 10, 50, 20]} | values


# 入口 → 一覧 → 商品。案内は入口からだけ行ける
SITE = {
    f"{BASE}/": [
        link("/list", "いちらん"),
        link("/about", "案内"),
        link("/gone", "無いページ"),
        link("/list", "隠れたリンク", visible=False),
        {"url": "https://other.example/", "text": "よそ"},
    ],
    f"{BASE}/list": [link("/item", "商品 A"), link("/", "トップ")],
    f"{BASE}/item": {"links": [link("/", "トップ")], "text": "値段は 100 円"},
    f"{BASE}/about": [link("/", "トップ")],
}


def ids(state_or_page):
    text = state_or_page.read_text(encoding="utf-8")
    data = json.loads(re.search(r'application/json">(.*?)</script>', text, re.S)[1])
    return data, {url.removeprefix(BASE): id_ for id_, url in data["urls"].items()}
