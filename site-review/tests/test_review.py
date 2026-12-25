"""AI を呼ばずに、巡回の記録からレポートまでを通す。"""

import json
import re

import pytest
from agentflow.common.fake_core import FakeCore, FakeStep
from agentflow.common.interface import AgentResult, CoreCapabilities
from agentflow.common.registry import Registry
from PIL import Image
from site_review import cli, settings
from site_review.material import Material, slices
from site_review.review import Review
from site_review.settings import (
    ConfigError,
    SiteSettings,
    load_settings,
    load_site_settings,
)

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
            r"^## 指摘 (\d+)（(.+?)、(\w+)）\n\n- 画面: .+?根拠: `(.+?)`", text, re.M
        )
        items = [
            {"from": [int(no)], "image": image, "top": None, "bottom": None, "severity": severity}
            | {"problem": f"確かめた {no}", "who": "人", "fix": "直す"}
            for no, _, severity, image in found
        ]
        step.result = answer(change({"findings": items, "dropped": []})).result

    step.action = act
    return step


def fake_settings(tmp_path, steps, cost=3, read_scope=True):
    core = FakeCore(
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


@pytest.fixture
def review(crawl, tmp_path):
    def start(steps, cost=3, site=SITE, only=None, check=None, browser=None, **options):
        run = crawl((browser or crawl.fake)(site))
        core, loaded = fake_settings(tmp_path, [*steps, *(check or [checked()])], cost)
        result = Review(
            crawl.site, run, loaded, only or SiteSettings(), log=lambda _: None, **options
        )
        page = result.go()
        assert page.is_file() and (page.parent / "map.html").is_file()
        return result.state, core, page

    start.fake = crawl.fake
    return start


def ids(state_or_page):
    text = state_or_page.read_text(encoding="utf-8")
    data = json.loads(re.search(r'application/json">(.*?)</script>', text, re.S)[1])
    return data, {url.removeprefix(BASE): id_ for id_, url in data["urls"].items()}


def test_whole_path(review):
    # 巡回は入口、一覧、案内、（無いページ）、商品の順に開く
    state, core, page = review(
        [
            goals("005"),
            looked(finding(), good=[{"page": "001", "text": "落ち着いた色"}]),
            looked(),
            step("link", 1),
            step("link", 1),
            step("done"),
        ]
    )
    data, by_path = ids(page)
    assert by_path["/item"] == "005"
    assert state["status"] == "done", state["reason"]
    [walk] = data["walks"]
    assert (walk["outcome"], walk["moves"], walk["least"]) == ("reached", 2, 2)
    # 壊れたリンク（中くらい）が、軽い指摘より前に来る
    assert [(f["no"], f["kind"]) for f in data["findings"]] == [(1, "事実"), (2, "デザイン")]
    assert data["cost"] == pytest.approx(0.7) and data["models"] == ["real"]
    assert core.steps == []


def test_walker_sees_only_its_own_folder_without_urls(review):
    state, core, _ = review([goals("005"), looked(), looked(), step("link", 1), step("give_up")])
    first = core.requests[3]
    assert first.access == "read-only" and first.readable_paths == (first.workdir,)
    assert {p.name for p in first.workdir.iterdir()} == {"task.md", "screen-1.jpg"}
    task = (first.workdir / "task.md").read_text(encoding="utf-8")
    assert "いちらん" in task and "隠れたリンク" not in task
    assert "http" not in task and "/list" not in task and "005" not in task
    # サイトの文字列は、プロンプトには入れない
    assert all("いちらん" not in r.prompt + r.system_prompt for r in core.requests)


def test_links_that_cannot_be_opened_return_to_the_same_page(review):
    lost = {"what": "商品が見つからない", "better": "入口に商品を並べる"}
    state, core, page = review(
        [
            goals("005"),
            looked(),
            looked(),
            step("link", 3),
            step("link", 4),
            step("give_up", None, lost),
        ]
    )
    [walk] = state["walks"]
    assert [s.get("kind") for s in walk["steps"]] == ["broken", "outside", None]
    assert {s["page"] for s in walk["steps"]} == {"001"} and walk["outcome"] == "gave_up"
    top = ids(page)[0]["findings"][0]
    assert (top["severity"], top["kind"], top["goals"]) == ("high", "移動", [1])
    assert top["before"] == [lost["what"]]


def test_wrong_end_detour_and_passing_by(review):
    state, *_ = review([goals("005"), looked(), looked(), step("link", 2), step("done")])
    assert state["walks"][0]["outcome"] == "wrong_end"
    assert "想定は" in next(f for f in state["findings"] if f["kind"] == "移動")["before"][0]

    walking = [step("link", 1), step("link", 1), step("back"), step("link", 1)]
    state, *_ = review([goals("005"), looked(), looked(), *walking])
    assert (state["walks"][0]["outcome"], state["walks"][0]["passed"]) == ("too_long", True)


def test_bad_answer_is_asked_again_with_the_reason(review):
    bad = finding(image="999-desktop-1.jpg")
    state, core, _ = review([goals("005"), looked(bad), looked(), looked(), step("done")])
    again = core.requests[2]
    assert again.workdir == core.requests[1].workdir
    assert "999-desktop-1.jpg はありません" in (again.workdir / "previous.md").read_text("utf-8")
    assert state["status"] == "done"


def test_design_failure_does_not_stop_the_walk(review):
    limit = answer({}, status="limit_exceeded", terminal_reason="max_turns")
    state, _, page = review(
        [goals("005"), limit, looked(), step("give_up", None, {"what": "a", "better": "b"})]
    )
    assert state["status"] == "done"
    assert ids(page)[0]["unseen"]["design_failed"]


def test_quote_is_checked_against_the_page(review):
    marks = [finding("005", quote="値段は100円"), finding("005", quote="無い文字")]
    state, *_ = review([goals("005"), looked(*marks), looked(), step("done")])
    design = [f["quoted"] for f in state["findings"] if f["kind"] == "デザイン"]
    assert design == [True, False]


def test_cost_limit_still_writes_the_report(review):
    # 上限 $1、1 回の上限 $0.5。3 回で $0.6 使うと、次の 1 回は始めない
    steps = [goals("005"), looked(), looked()]
    for one in steps:
        object.__setattr__(one.result, "cost_usd", 0.2)
    state, core, page = review(steps, cost=1)
    assert (state["status"], state["cost_usd"]) == ("limit", pytest.approx(0.6))
    assert ids(page)[0]["walks"][0]["outcome"] == ""


def test_unknown_cost_counts_as_the_cap(review):
    state, *_ = review([answer({}, cost=None, status="failed", error_kind="auth")])
    assert (state["status"], state["cost_usd"]) == ("error", 0.5)
    assert state["calls"][0]["estimated"]


def test_usage_limit_waits_or_stops(review):
    waits = []
    blocked = {"status": "failed", "error_kind": "usage_limit"}
    options = {"sleep": waits.append, "clock": lambda: 1000.0}
    state, *_ = review(
        [answer({}, retry_at=1100, **blocked), goals("005"), looked(), looked(), step("done")],
        **options,
    )
    assert waits == [160] and state["status"] == "done"
    state, *_ = review([answer({}, retry_at=9000, **blocked)], **options)
    assert state["status"] == "limit"


def test_goals_that_cannot_be_walked_are_dropped(review):
    site = SITE | {f"{BASE}/list": [link("/item", "商品 A", visible=False)]}
    state, *_ = review([goals("005"), looked(), looked()], site=site)
    assert state["walks"] == [] and "着けません" in state["dropped"][0]["dropped"]
    state, *_ = review([goals("001"), looked(), looked()])
    assert "入口の画面だけ" in state["dropped"][0]["dropped"]


def test_wanted_goals_come_first(review):
    wanted = SiteSettings(goals=("返品したい",))
    state, core, _ = review(
        [goals("005"), goals(goal="返品したい"), looked(), looked()], only=wanted
    )
    assert "同じ言葉" in (core.requests[1].workdir / "previous.md").read_text("utf-8")
    assert state["dropped"][0]["goal"] == "返品したい"


def test_hidden_pages_are_never_shown(review):
    state, core, page = review(
        [goals("005"), looked(), looked(), step("link", 2), step("done")],
        only=SiteSettings(hide=("/about",)),
    )
    assert state["walks"][0]["steps"][0]["kind"] == "hidden"
    # 見せない設定のせいかもしれないので、指摘にも失敗の数にも入れない
    assert state["walks"][0]["outcome"] == "hidden"
    assert [f["kind"] for f in state["findings"]] == ["事実"]
    assert "ほかに" not in ids(page)[0]["headline"][1]
    folders = {r.workdir for r in core.requests}
    assert not any(p.name.startswith("003") for f in folders for p in f.iterdir())
    assert "003" not in (core.requests[0].workdir / "task.md").read_text("utf-8")


def test_report_does_not_let_the_site_break_out(review):
    site = SITE | {
        f"{BASE}/about": {"links": [], "headings": [{"level": 1, "text": "</script><b>"}]}
    }
    _, _, page = review([goals("005"), looked(), looked(), step("done")], site=site)
    assert "</script><b>" not in page.read_text(encoding="utf-8")


# --- 指摘を確かめる ---


def test_trouble_on_the_right_page_is_not_getting_lost(review):
    thin = {"what": "大きさが無い", "better": "大きさを書く"}
    walking = [step("link", 1), step("link", 1), step("done", None, thin)]
    state, *_ = review([goals("005"), looked(), looked(), *walking])
    assert [f["kind"] for f in state["findings"]] == ["事実", "説明"]


def test_going_deeper_after_arriving_is_still_reached(review):
    thin = {"what": "どれか分からない", "better": "説明を足す"}
    walking = [step("link", 1), step("link", 1, thin), step("done")]
    state, _, page = review([goals("002"), looked(), looked(), *walking])
    [walk] = ids(page)[0]["walks"]
    assert (walk["outcome"], walk["passed"]) == ("reached", False)
    assert (walk["moves"], walk["least"], walk["arrived"]) == (1, 1, True)
    assert [f["kind"] for f in state["findings"]] == ["事実", "説明"]


def test_giving_up_on_the_right_page_is_not_reached(review):
    lost = {"what": "値段が無い", "better": "値段を書く"}
    state, *_ = review(
        [goals("002"), looked(), looked(), step("link", 1), step("give_up", None, lost)]
    )
    assert state["walks"][0]["outcome"] == "gave_up"
    assert [(f["kind"], f["severity"]) for f in state["findings"]][0] == ("説明", "high")


def test_trouble_after_a_hidden_page_is_not_reported(review):
    confused = [{"what": f"迷い {n}", "better": "直す"} for n in range(3)]
    walking = [step("link", 2, confused[0]), step("link", 1, confused[1]), step("done")]
    state, *_ = review(
        [goals("002"), looked(), looked(), *walking], only=SiteSettings(hide=("/about",))
    )
    assert state["walks"][0]["outcome"] == "reached"
    texts = [text for f in state["findings"] for text in f["before"]]
    assert "迷い 0" in texts and "迷い 1" not in texts


def test_start_page_is_not_named_after_a_back_link(review):
    _, _, page = review([goals("005"), looked(), looked(), step("done")])
    assert ids(page)[0]["names"]["001"] == "共通のタイトル"


def test_checker_merges_drops_and_ranks(review):
    def change(data):
        # 1 は壊れたリンク（事実）、2〜4 はデザイン
        items = {f["from"][0]: f for f in data["findings"]}
        merged = items[4] | {"from": [4, 2], "severity": "high", "top": 5, "bottom": 9}
        return {"findings": [items[1], merged], "dropped": [{"no": 3, "reason": "写っている"}]}

    found = [finding(problem="甲"), finding(problem="乙"), finding("005", problem="丙")]
    state, core, page = review(
        [goals("005"), looked(*found), looked(), step("link", 1), step("link", 1), step("done")],
        check=[checked(change)],
    )
    first, second = ids(page)[0]["findings"]
    assert (first["no"], first["before"], first["also"]) == (1, ["丙", "甲"], ["001"])
    assert (first["page"], first["top"], first["severity"]) == ("005", 5, "high")
    assert second["kind"] == "事実"
    [gone] = ids(page)[0]["check"]["dropped"]
    assert (gone["problem"], gone["reason"]) == ("乙", "写っている")
    shown = {p.name for p in core.requests[-1].workdir.iterdir()}
    assert "005-desktop-1.jpg" in shown


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d | {"findings": d["findings"][1:]},  # 抜け
        lambda d: d | {"findings": [*d["findings"], d["findings"][0]]},  # 重なり
        lambda d: (
            d
            | {
                "findings": [f for f in d["findings"] if f["from"] != [2]],
                "dropped": [{"no": 2, "reason": "事実を外す"}],
            }
        ),
        lambda d: d | {"findings": [f | {"image": "009-desktop-1.jpg"} for f in d["findings"]]},
        lambda d: d | {"findings": [f | {"from": [9]} for f in d["findings"]]},
    ],
)
def test_unusable_check_keeps_the_findings(review, change):
    state, core, page = review(
        [goals("005"), looked(finding(problem="元の文")), looked(), step("done")],
        check=[checked(change), checked(change)],
    )
    assert state["status"] == "done" and not state["check"]["done"] and state["check"]["note"]
    assert "元の文" in [f["problem"] for f in state["findings"]]
    assert core.steps == []


def test_measured_facts_reach_the_ai(review):
    facts = {"height": 9000, "overflow_x": 0, "overflowing": [], "cut": False}
    folded = {"text": "提案", "y": 850, "mark": False, "fields": 1, "buttons": 2, "links": 0}
    faint = {"ratio": 2.1, "need": 4.5, "text": "薄い", "y": 8900, "count": 3}
    facts |= {"folded": [folded], "folded_count": 1, "faint": [faint], "small": [], "tiny": []}

    class Browser(review.fake):
        def shoot(self, directory):
            taken = super().shoot(directory)
            Image.new("RGB", (1280, 9000)).save(directory / "desktop-full.jpg")
            taken["views"]["desktop"] = facts
            return taken

    _, core, _ = review([goals("005"), looked(), looked(), step("done")], browser=Browser)
    text = (core.requests[1].workdir / "task.md").read_text("utf-8")
    assert (
        "「提案」。中に入力欄 1 個、ボタン 2 個。ブラウザ標準の開く印（三角）は消してある" in text
    )
    assert "`001-desktop-2.jpg` の上から 2%" in text
    assert "比が 2.1（目安は 4.5 以上）の文字が 3 か所" in text and "見せていない下のほう" in text
    assert "1 画面の高さの 11 倍" in text
    assert "スマホ幅: 折りたたみ" in text  # 古い巡回の記録には、測った値が無い


def test_long_pages_are_cut(tmp_path):
    assert slices(800, 800) == [(0, 800)] and slices(500, 800) == [(0, 500)]
    assert slices(3300, 800) == [(0, 800), (800, 2800), (2800, 3300)]
    assert slices(820, 800) == [(0, 800)]  # 細い切れ端は捨てる


def test_cut_images_have_the_right_size(crawl, tmp_path):
    run = crawl(crawl.fake(SITE))
    pages = crawl.site.run_dir(run.id) / "pages"
    run.pages[f"{BASE}/"]["views"]["desktop"]["height"] = 3300
    Image.new("RGB", (1280, 3300)).save(pages / "001" / "desktop-full.jpg")
    mat = Material(run, pages, tmp_path / "images", SiteSettings())
    shots = mat.shots("001", "desktop")
    assert [Image.open(p).size for p in shots[1:]] == [(1280, 2000), (1280, 500)]
    # 下のほうのリンクは、写っている画像の番号が付く
    run.pages[f"{BASE}/"]["links"][0] |= {"first_view": False, "box": [0, 2900, 10, 10]}
    assert mat.choices("001")[0].part == 3


# --- 設定 ---


def test_example_config_is_valid():
    loaded = load_settings(settings.PROJECT / "config.example.toml")
    assert loaded.resolve("walker").core.name == "claude"


def test_core_without_read_scope_is_refused(tmp_path):
    with pytest.raises(ConfigError, match="読み取り範囲"):
        fake_settings(tmp_path, [], read_scope=False)


def test_site_settings(tmp_path):
    assert load_site_settings(tmp_path) == SiteSettings()
    path = tmp_path / "site.toml"
    path.write_text('goals = ["買う"]\nhide = ["/admin", "/c/"]\n', encoding="utf-8")
    site = load_site_settings(tmp_path)
    assert site.goals == ("買う",)
    assert [site.hides(f"{BASE}{p}") for p in ("/admin", "/admin/x?a=1", "/administrator")] == [
        True,
        True,
        False,
    ]
    for bad in ('hidden = ["/a"]', 'hide = "/a"', 'hide = ["admin"]', 'hide = ["/"]'):
        path.write_text(bad, encoding="utf-8")
        with pytest.raises(ConfigError):
            load_site_settings(tmp_path)


def test_run_checks_the_settings_before_the_browser(tmp_path, monkeypatch):
    def fail(*_):
        raise AssertionError("ブラウザを開こうとした")

    monkeypatch.setattr(cli, "_browser", fail)
    shared = ["run", "--data", str(tmp_path), "http://localhost/"]
    assert cli.main([*shared, "--config", str(tmp_path / "none.toml")]) == 2
    example = str(settings.PROJECT / "config.example.toml")
    assert cli.main([*shared, "--config", example, "--reuse"]) == 2
