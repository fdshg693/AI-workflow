"""評価をまたぐところ。台帳、見る画面の選び方、続けて回す、途中から続ける。"""

import json
import re

import pytest
from PIL import Image
from review_scripts import (
    BASE,
    SITE,
    answer,
    checked,
    fake_settings,
    finding,
    goals,
    ids,
    link,
    looked,
    step,
)
from site_review import cli, feedback, ledger
from site_review.changes import same_screen
from site_review.review import Review, next_round, one_round, unfinished
from site_review.settings import SiteSettings
from site_review.store import StoreError, read_json, write_json

PAGES = {url: links for url, links in SITE.items()}
PAGES[f"{BASE}/"] = [link("/list", "いちらん"), link("/about", "案内")]  # 壊れたリンクは無い


@pytest.fixture
def play(crawl, tmp_path):
    """台本を渡して 1 回評価する。``run`` を渡すと、巡回し直さない。"""

    def start(steps, *, compared=(), run=None, site=PAGES, pages=4, cost=3, only=None, **options):
        run = run or crawl(crawl.fake(site))
        core, loaded = fake_settings(tmp_path, steps, cost)
        core.compared = list(compared)
        object.__setattr__(loaded, "max_design_pages", pages)
        options = {"sleep": lambda _: None, "log": lambda _: None} | options
        result = Review(crawl.site, run, loaded, only or SiteSettings(), **options)
        result.page = result.go()
        result.core, result.loaded = core, loaded
        return result

    start.site = crawl.site
    start.crawl = lambda site=PAGES: crawl(crawl.fake(site))
    return start


def same(*pairs, known=()):
    """``pairs`` は (今回の番号, 台帳の番号)。``known`` は {台帳の番号: 答え}。"""
    pairs, known = dict(pairs), dict(known)

    def change(data):
        for item in data["findings"]:
            item["same_as"] = pairs.get(item["from"][0], [])
        matched = {id_ for item in data["findings"] for id_ in item["same_as"]}
        data["known"] = [
            k | {"state": known.get(k["id"], k["state"])}
            for k in data["known"]
            if k["id"] not in matched
        ]
        return data

    return checked(change)


def book(play):
    return read_json(play.site.home / "ledger.json")


def text(review, role):
    request = next(r for r in review.core.requests if r.workdir.name.endswith(role))
    return (request.workdir / "task.md").read_text("utf-8")


def quiet(*findings, check=None, target="004"):
    """入口と一覧を見て、商品まで最短で歩く 1 回。"""
    return (
        [goals(target), looked(*findings), looked()]
        + [step("link", 1), step("link", 1), step("done")]
        + [check or checked()]
    )


# --- 台帳 ---


def test_new_again_and_fixed(play):
    first = play(quiet(finding(problem="甲"), finding(problem="乙"), finding(problem="丙")))
    assert first.state["diff"]["first"]
    assert [f["ledger"] for f in first.state["findings"]] == ["K1", "K2", "K3"]
    # 2 回目: K1 が今回も挙がり、K2 は直っていて、K3 は決められない。丁は新しい
    check = same((1, ["K1"]), known={"K2": "gone", "K3": "unsure"})
    second = play(quiet(finding(problem="甲の言い換え"), finding(problem="丁"), check=check))
    assert [(f["ledger"], f["change"], f["times"]) for f in second.state["findings"]] == [
        ("K1", "again", 2),
        ("K4", "new", 1),
    ]
    diff = ids(second.page)[0]["diff"]
    assert [e["id"] for e in diff["fixed"]] == ["K2"]
    assert [(e["id"], e["how"]) for e in diff["left"]] == [("K3", "unsure")]
    status = {e["id"]: e["status"] for e in book(play)["findings"]}
    assert status == {"K1": "open", "K2": "fixed", "K3": "open", "K4": "open"}
    # 3 回目: 直ったはずの K2 が、また出た
    check = same((1, ["K2"]))
    third = play(quiet(finding(problem="乙"), check=check))
    assert third.state["findings"][0]["change"] == "back"
    assert next(e for e in book(play)["findings"] if e["id"] == "K2")["status"] == "open"


def test_nothing_is_fixed_without_a_new_picture(play):
    first = play(quiet(finding(problem="甲")))
    again = play(quiet(finding(problem="乙")), run=first.run_record)
    assert "残っているかを確かめる" not in text(again, "checker")
    assert [(e["id"], e["how"]) for e in again.state["diff"]["left"]] == [("K1", "unasked")]


def test_old_findings_are_checked_even_when_nothing_new_is_found(play):
    play(quiet(finding(problem="甲")))
    second = play(quiet(check=same(known={"K1": "gone"})))
    assert [e["id"] for e in second.state["diff"]["fixed"]] == ["K1"]
    assert "`001-desktop-1.jpg`" in text(second, "checker")


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d["findings"][0].update(same_as=["K9"]),  # 無い番号
        lambda d: d["findings"][0].update(same_as="K1"),
        lambda d: [f.update(same_as=["K1"]) for f in d["findings"]],  # 2 つに同じ番号
        lambda d: d.update(known=[]),  # 答えの抜け
        lambda d: d["known"][0].update(state="maybe"),
        lambda d: (d["findings"][0].update(same_as=["K1"]), d["known"][0].update(state="gone")),
    ],
)
def test_unusable_matching_is_refused_and_not_recorded(play, change):
    play([goals("004"), looked(finding(problem="甲"), finding("002")), looked(), *quiet()[3:]])
    before = book(play)

    def broken(data):
        change(data)
        return data

    found = [finding(problem="乙"), finding(problem="丙")]
    second = play([*quiet(*found)[:-1], checked(broken), checked(broken)])
    assert second.state["check"]["note"] and second.state["diff"] is None
    assert book(play) == before
    assert [f["problem"] for f in second.state["findings"]] == ["乙", "丙"]


def test_a_shared_part_is_one_finding_until_fixed_everywhere(play):
    play(quiet(finding(problem="?が小さい")))
    # 別の種類の画面で挙がった、同じ部品の同じ問題
    steps = [goals("004"), looked(finding("002", problem="?が小さい")), *quiet()[2:]]
    second = play([*steps[:-1], same((1, ["K1"]))])
    assert [(f["ledger"], f["change"]) for f in second.state["findings"]] == [("K1", "again")]
    [entry] = book(play)["findings"]
    assert (entry["path"], entry["also"]) == ("/list", ["/"])
    # 残っているかは、両方の画面を見て決める
    third = play(quiet(check=same(known={"K1": "gone"})))
    asked = text(third, "checker")
    assert "`002-desktop-1.jpg`" in asked and "`001-desktop-1.jpg`" in asked
    assert [e["id"] for e in third.state["diff"]["fixed"]] == ["K1"]


def test_not_fixed_while_a_known_screen_was_not_opened(play):
    first = play([goals("004"), looked(finding(problem="甲"), finding("002")), *quiet()[2:]])
    data = book(play)
    data["findings"] = data["findings"][:1]
    data["findings"][0]["also"] = ["/about"]
    run = play.crawl()
    view = ledger.Ledger(play.site, data, first.mat)
    view.ids.pop("/about")
    view.mat.run = run
    state = first.state | {"id": "20990101-000000", "design": {"pages": {}}, "walks": []}
    answers = {"K1": {"state": "gone", "reason": "無い"}}
    checked_ = {"findings": [], "known": answers, "duplicates": []}
    result = view.settle(state, checked_, lambda found: found)
    assert result["findings"][0]["status"] == "open" and state["diff"]["fixed"] == []
    assert state["diff"]["left"][0]["how"] == "unsure"


def test_merged_entries_remember_every_screen(play):
    def pair(data):
        return data | {"duplicates": [["K1", "K2"]]}

    play([goals("004"), looked(finding(problem="甲"), finding("002", problem="甲")), *quiet()[2:]])
    play(quiet(check=checked(pair)))
    [entry] = book(play)["findings"]
    assert {entry["path"], *entry["also"]} == {"/", "/list"}


def test_checker_is_told_which_screens_can_match(play):
    play([goals("004"), looked(finding(problem="甲"), finding("002", problem="乙")), *quiet()[2:]])
    second = play(quiet(finding(problem="丙")))
    kinds = dict(
        re.findall(r"^## (指摘 1|K\d).*?画面の種類: (\d+)", text(second, "checker"), re.M | re.S)
    )
    assert kinds == {"指摘 1": "1", "K1": "1", "K2": "2"}


def test_one_finding_can_match_two_old_ones_without_joining_them(play):
    play(quiet(finding(problem="甲"), finding(problem="乙")))
    second = play(quiet(finding(problem="甲と乙"), check=same((1, ["K2", "K1"]))))
    assert [(e["id"], e["problem"], e["merged"]) for e in book(play)["findings"]] == [
        ("K1", "甲", []),
        ("K2", "乙", []),
    ]
    [found] = second.state["findings"]
    assert (found["ledger"], found["with"], found["change"]) == ("K1", ["K2"], "again")
    diff = second.state["diff"]
    assert (diff["going"], diff["left"]) == (2, [])
    # 片方だけ直せば、そちらだけが「直った」になる
    third = play(quiet(check=same(known={"K1": "gone"})))
    assert [e["id"] for e in third.state["diff"]["fixed"]] == ["K1"]
    assert third.state["diff"]["going"] == 1


def test_old_entries_that_say_the_same_are_merged(play):
    def pair(*group, **states):
        def change(data):
            for item in data["known"]:
                item["state"] = states.get(item["id"], "there")
            return data | {"duplicates": [list(group)]}

        return checked(change)

    first = play(quiet(finding(problem="甲"), finding(problem="甲と同じ"), finding(problem="乙")))
    second = play(quiet(check=pair("K2", "K1")))
    assert [(e["id"], e["times"], e["how"]) for e in second.state["diff"]["left"]] == [
        ("K1", 1, "there"),
        ("K3", 1, "there"),
    ]
    assert ledger.locate(book(play), "K2") == (first.state["id"], 2)
    # 同じなのに答えが食い違えば、使わない
    split = [pair("K1", "K3", K1="gone"), pair("K1", "K3", K1="gone")]
    third = play([*quiet()[:-1], *split])
    assert not third.state["check"]["done"] and len(book(play)["findings"]) == 2
    fourth = play(quiet(check=pair("K1", "K3", K1="gone", K3="gone")))
    assert [e["id"] for e in fourth.state["diff"]["fixed"]] == ["K1"]
    assert fourth.state["diff"]["left"] == []


def test_broken_links_are_matched_without_the_checker(play):
    first = play(quiet(target="005"), site=SITE)
    assert [f["ledger"] for f in first.state["findings"]] == ["K1"]
    second = play(quiet(target="005"), site=SITE)
    assert (second.state["findings"][0]["ledger"], second.state["findings"][0]["times"]) == (
        "K1",
        2,
    )
    third = play(quiet()[:-1])  # 指摘も確かめるものも無ければ、確かめる役は呼ばない
    assert [e["id"] for e in third.state["diff"]["fixed"]] == ["K1"]


def test_verdicts_change_the_next_review(play):
    play(quiet(finding(problem="外れの指摘"), finding(problem="好みの指摘"), finding()))
    args = ["feedback", "--data", str(play.site.data), play.site.name]
    assert cli.main([*args, "1=外れ: 仕様どおり", "K2=好みの問題"]) == 0
    assert [bool(e["verdict"]) for e in book(play)["findings"]] == [True, True, False]
    assert cli.main([*args, "K9=外れ", "3=当たり"]) == 2
    assert not book(play)["findings"][2]["verdict"]

    check = same((1, ["K1"]), (2, ["K2"]))
    second = play(quiet(finding(problem="また外れ"), finding(problem="また好み"), check=check))
    task = text(second, "design")
    known, tastes = task.split("# このサイトの好み")
    assert "外れの指摘（持ち主の説明: 仕様どおり）" in known and "好みの指摘" in tastes
    assert "好みの指摘" in text(second, "checker").split("# このサイトの好み")[1]
    assert [f["ledger"] for f in second.state["findings"]] == ["K2"]
    assert second.state["findings"][0]["verdict"]["verdict"] == "taste"
    assert [f["ledger"] for f in second.state["diff"]["muted"]] == ["K1"]
    assert all(e["id"] != "K1" for e in second.state["diff"]["left"])


def test_walker_is_never_told_about_the_past(play):
    play(quiet(finding(problem="秘密の指摘")))
    second = play(quiet())
    walks = [r for r in second.core.requests if r.workdir.name.endswith("walker")]
    assert walks
    for request in walks:
        task = (request.workdir / "task.md").read_text("utf-8")
        assert "秘密の指摘" not in task and "前の評価" not in task


def test_newly_hidden_pages_leave_the_tasks(play):
    play([goals("004"), looked(finding("002", problem="一覧の指摘")), looked(), *quiet()[3:]])
    second = play(
        [goals("003"), looked(finding(problem="乙")), step("done"), checked()],
        only=SiteSettings(hide=("/list",)),
    )
    for request in second.core.requests:
        assert "一覧の指摘" not in (request.workdir / "task.md").read_text("utf-8")


def test_past_goals_are_shown_to_the_goal_maker(play):
    play(quiet())
    assert "前の評価で確かめた目的" in text(play(quiet()), "goals")


def test_the_owner_chooses_what_to_check_first(play, monkeypatch, capsys):
    monkeypatch.setattr(ledger, "MAX_ASK", 1)
    old = play(quiet(finding(problem="甲"), finding(problem="乙"), finding(problem="丙")))
    assert ledger.Ledger(play.site, book(play), old.mat)._to_ask() == []  # 撮り直していない
    second = play(quiet(check=same(known={"K3": "gone"})), first=["K3"])
    assert [e["id"] for e in second.state["diff"]["fixed"]] == ["K3"]
    assert read_json(second.home / "start.json")["check"] == ["K3"]

    _, loaded = fake_settings(play.site.data, [])
    monkeypatch.setattr(cli, "load_settings", lambda _: loaded)
    args = ["run", f"{BASE}/", "--data", str(play.site.data), "--name", play.site.name, "--reuse"]
    for given, why in [(["K9"], "無い番号"), (["K3"], "直ったか"), (["K1", "K2"], "1 件まで")]:
        assert cli.main([*args, "--check", *given]) == 2
        assert why in capsys.readouterr().err


def test_export_for_the_one_who_fixes(play, capsys):
    def placed(data):
        for item in data["findings"]:
            item |= {"top": 10, "bottom": 20}
        return data

    found = [finding(problem="甲"), finding(problem="乙", severity="high"), finding()]
    review = play(quiet(*found, check=checked(placed)))
    args = ["--data", str(play.site.data), play.site.name]
    assert cli.main(["feedback", *args, "K3=外れ"]) == 0

    def export(*ids):
        assert cli.main(["export", *args, *ids]) == 0
        [path] = sorted(play.site.home.glob("exports/*.md"))[-1:]
        text = path.read_text("utf-8")
        path.unlink()
        return text, re.findall(r"^## (K\d+)", text, re.M)

    text, found = export()
    assert found == ["K1", "K2"] and "外れ" not in text  # K1 は重いので、1 番になった乙
    image = re.search(r"`(reviews/.+?\.jpg)` の 10〜20%", text)[1]
    assert (play.site.home / image).is_file() and review.state["id"] in image
    assert play.site.home.resolve().as_posix() in text
    text, found = export("k2", "K3", "K2")
    assert found == ["K2", "K3"] and "持ち主の判断: 外れ" in text
    assert cli.main(["export", *args, "K1", "K9"]) == 2
    assert not list(play.site.home.glob("exports/*.md"))


# --- 今までの評価の取り込み ---


def test_ledger_is_built_from_older_reviews(play):
    review = play(
        [goals("004"), looked(finding(problem="甲")), looked(), step("link", 2)]
        + [step("give_up", None, {"what": "迷い", "better": "直す"}), checked()],
        site=PAGES,
    )
    state = review.state
    # 前の版の形: 確かめた記録も、台帳の番号も無く、目的は 1 つだけ
    old = json.loads(json.dumps(state))
    for key in ("check", "diff", "round"):
        old.pop(key)
    for item in old["findings"]:
        for key in ("ledger", "change", "times", "verdict", "same_as", "fact", "also", "before"):
            item.pop(key)
        item["goal"] = (item.pop("goals") or [None])[0]
    write_json(review.home / "review.json", old)
    (play.site.home / "ledger.json").unlink()
    feedback.add(review.home, ["1=当たり"], [])
    built = ledger.load(play.site, lambda _: None)
    assert built["reviews"] == [state["id"]] and len(built["findings"]) == 2
    assert built["findings"][0]["verdict"]["verdict"] == "hit"
    assert len(built["looks"]) == 4
    # 見せない画面に当たった目的の指摘は、取り込まない
    old["walks"][0]["steps"][0]["kind"] = "hidden"
    write_json(review.home / "review.json", old)
    [entry] = ledger.load(play.site, lambda _: None)["findings"]
    assert entry["kind"] == "デザイン"


# --- 見る画面の選び方 ---


def test_unseen_screens_come_first(play):
    first = play([goals("004"), looked(), *quiet()[3:]], pages=2)
    assert list(first.state["design"]["pages"]) == ["001", "002"]
    assert (first.state["diff"]["unseen_before"], first.state["diff"]["unseen"]) == (4, 2)
    second = play([goals("004"), looked(), *quiet()[3:]], pages=2)
    assert list(second.state["design"]["pages"]) == ["003", "004"]
    assert second.state["diff"]["unseen"] == 0


def test_quiet_screens_wait_until_they_change(play):
    run = play.crawl()
    looks = [(finding(),), (), (), ()]
    for found in looks:
        # 1 回に 4 画面。入口（1 回目だけ指摘あり）は、2 回続けて何も無ければ後ろへ回る
        steps = [goals("004"), looked(*found), looked(), *quiet()[3:]]
        last = play(steps, run=run, pages=4)
    data = book(play)
    data["looks"] = [x for x in data["looks"] if x["path"] != "/about" or x["new"]]
    data["looks"] += [{**data["looks"][0], "path": "/about", "type": "/about", "new": 1}] * 9
    view = ledger.Ledger(play.site, data, last.mat)
    # 9 回見ていても、指摘が続く画面のほうが、2 回続けて何も無い画面より先
    assert last.mat.urls[view.order([])[0]] == f"{BASE}/about"
    changed = PAGES | {f"{BASE}/list": {"links": PAGES[f"{BASE}/list"], "text": "まったく別の文章"}}
    after = play.crawl(changed)
    review = play(quiet(), run=after)
    view = ledger.Ledger(play.site, data, review.mat)
    assert [review.mat.urls[i].removeprefix(BASE) for i in view.order([])[:2]] == [
        "/list",
        "/about",
    ]


def test_small_moving_parts_are_not_a_change(tmp_path):
    def shot(name, text, box=None, color=0, height=800):
        folder = tmp_path / name
        folder.mkdir()
        for view in ("desktop", "mobile"):
            image = Image.new("RGB", (640, 400), "white")
            if box:
                image.paste((color,) * 3, box)
            image.save(folder / f"{view}.jpg")
        views = {view: {"height": height} for view in ("desktop", "mobile")}
        return {"text": text, "fingerprint": text, "views": views}, folder

    words = "商品の一覧です。気になる品を選んでください。送料は全国で同じです。"
    base = shot("a", words + "12:34 残り 5 件")
    assert same_screen(*base, *shot("b", words + "09:01 残り 12 件", (0, 0, 60, 20)))
    assert not same_screen(*base, *shot("c", words, (0, 0, 640, 100)))  # 上の帯ができた
    assert not same_screen(*base, *shot("d", words + "ただいま休業しています"))
    assert not same_screen(*base, *shot("e", words, height=1600))


# --- 続けて回す ---


def state_of(new=1, status="done", done=True, cost=0.5, **round_):
    return {
        "round": one_round() | {"of": 9} | round_,
        "status": status,
        "check": {"done": done},
        "findings": [{"change": "new"}] * new + [{"change": "again"}],
        "cost_usd": cost,
        "seconds": 60.0,
    }


def test_when_to_go_on(tmp_path):
    _, loaded = fake_settings(tmp_path, [])  # 上限 $3、10 分。1 回の上限は、どの役割も $0.5
    following, _ = next_round(state_of(), loaded)
    assert (following["no"], following["spent_usd"], following["quiet"]) == (2, 0.5, 0)
    following, _ = next_round(state_of(new=0), loaded)
    assert following["quiet"] == 1
    for state, why in [
        (state_of(new=0, quiet=1), "続けて無かった"),
        (state_of(status="limit"), "途中で"),
        (state_of(done=False), "途中で"),
        (state_of(spent_usd=1.2), "費用"),
        (state_of(spent_seconds=600), "時間"),
        (state_of(no=9), ""),
    ]:
        following, reason = next_round(state, loaded)
        assert following is None and why in reason


def test_earlier_rounds_count_toward_the_limit(play):
    review = play(
        [goals("004"), checked()], round_=one_round() | {"no": 2, "of": 3, "spent_usd": 1.95}
    )
    assert review.state["status"] == "limit" and review.state["cost_usd"] < 0.3


def test_rounds_from_the_command(play, monkeypatch, capsys):
    run = play.crawl()
    steps = [*quiet(finding()), *quiet(), *quiet(), *quiet()]
    core, loaded = fake_settings(play.site.data, steps, cost=9)
    monkeypatch.setattr(cli, "load_settings", lambda _: loaded)
    args = ["run", "--data", str(play.site.data), "--name", play.site.name, f"{BASE}/", "--reuse"]
    assert cli.main([*args, "--rounds", "5"]) == 0
    out = capsys.readouterr().out
    assert out.count("レポート:") == 3 and "2 回続けて無かった" in out
    assert {read_json(p)["run"] for p in play.site.home.glob("reviews/*/review.json")} == {run.id}
    assert cli.main([*args, "--resume"]) == 2  # 一緒には使えない
    assert cli.main([*args, "--rounds", "0"]) == 2


# --- 途中から続ける ---


def test_resume_does_not_repeat_finished_calls(play):
    broken = answer({}, status="failed", error_kind="auth")
    first = play([goals("004"), looked(finding(problem="甲")), looked(), step("link", 1), broken])
    assert first.state["status"] == "error" and first.state["diff"] is None
    assert not (play.site.home / "ledger.json").exists()
    assert unfinished(play.site) == first.home
    spent = first.state["cost_usd"]

    rest = [step("link", 1), step("done"), checked()]
    again = play(rest, run=first.run_record, home=first.home)
    assert again.core.steps == [] and len(again.core.requests) == 3
    assert again.home == first.home and again.state["status"] == "done"
    assert again.state["cost_usd"] == pytest.approx(spent + 0.3)
    assert len(again.state["calls"]) == 9
    assert [s["page"] for s in again.state["walks"][0]["steps"]] == ["001", "002", "004"]
    assert book(play)["reviews"] == [first.state["id"]]
    with pytest.raises(StoreError, match="終わっています"):
        unfinished(play.site)


def test_resume_after_the_ledger_was_written_does_not_count_twice(play):
    first = play(quiet(finding(problem="甲")))
    before = book(play)
    # 台帳を書いた直後に落ちた
    state = read_json(first.home / "review.json")
    state["check"]["done"] = False
    write_json(first.home / "review.json", state)
    again = play([], run=first.run_record, home=first.home)
    assert again.state["status"] == "done" and book(play) == before


def test_resume_shows_what_is_hidden_now_to_nobody(play):
    broken = answer({}, status="failed", error_kind="auth")
    first = play([goals("004"), looked(), looked(), step("link", 1), broken])
    rest = [goals("004"), looked(), step("give_up", None, {"what": "a", "better": "b"}), checked()]
    again = play(
        rest, run=first.run_record, home=first.home, only=SiteSettings(hide=("/about", "/list"))
    )
    assert all(
        "案内" not in (r.workdir / "task.md").read_text("utf-8")
        for r in again.core.requests
        if r.workdir.name.endswith("goals")
    )


def test_checker_is_tried_again(play):
    bad = answer({"findings": "x"})
    first = play([*quiet(finding())[:-1], bad, bad])
    assert first.state["status"] == "done" and not first.state["check"]["done"]
    again = play([checked()], run=first.run_record, home=first.home)
    assert again.state["check"]["done"] and len(again.core.requests) == 1


def test_old_or_missing_reviews_cannot_be_resumed(play):
    with pytest.raises(StoreError, match="評価がありません"):
        unfinished(play.site)
    first = play([answer({}, status="failed", error_kind="auth")])
    (first.home / "start.json").unlink()
    with pytest.raises(StoreError, match="古い評価"):
        unfinished(play.site)
