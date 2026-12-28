"""画面どうしの文章の食い違い。"""

import pytest
from review_scripts import (
    BASE,
    SITE,
    answer,
    checked,
    fake_settings,
    goals,
    ids,
    looked,
    step,
)
from site_review import cli
from site_review.compare import PAGE, shown
from site_review.material import Material
from site_review.review import Review
from site_review.settings import SiteSettings
from site_review.store import read_json

STEPS = [goals("004"), looked(), looked(), step("link", 1), step("link", 1), step("done")]


def pages(about="受付は 9 時から。", item="受付は 10 時から。"):
    return {
        f"{BASE}/": SITE[f"{BASE}/"][:2],
        f"{BASE}/list": SITE[f"{BASE}/list"],
        f"{BASE}/about": {"links": [], "text": about},
        f"{BASE}/item": {"links": [], "text": item},
    }


def conflict(*quotes, **values):
    quotes = quotes or (("003", "受付は9時から"), ("004", "受付は 10 時から"))
    item = {"problem": "受付の時刻が違う", "who": "来る人", "fix": "そろえる", "severity": "high"}
    item["quotes"] = [{"page": page, "text": text} for page, text in quotes]
    return answer({"findings": [item | values]})


@pytest.fixture
def play(crawl, tmp_path):
    def start(compared, site=None, check=None, only=None):
        run = crawl(crawl.fake(site or pages()))
        core, loaded = fake_settings(tmp_path, [*STEPS, check or checked()])
        core.compared = list(compared)
        options = {"sleep": lambda _: None, "log": lambda _: None}
        result = Review(crawl.site, run, loaded, only or SiteSettings(), **options)
        result.page = result.go()
        result.core = core
        return result

    start.site = crawl.site
    return start


def last_task(review):
    return (review.core.requests[-1].workdir / "task.md").read_text("utf-8")


def test_conflict_reaches_the_report_with_both_screens(play):
    review = play([conflict()])
    [found] = ids(review.page)[0]["findings"]
    assert (found["kind"], found["page"], found["also"]) == ("食い違い", "003", ["004"])
    assert [q["page"] for q in found["quotes"]] == ["003", "004"]
    seen = {p.name for p in review.core.requests[-1].workdir.iterdir()}
    assert {"003-desktop-1.jpg", "004-desktop-1.jpg"} <= seen
    assert "プログラムが確かめた文: 003「受付は9時から」 / 004" in last_task(review)
    asked = review.core.compare_requests[0].workdir
    assert [p.name for p in asked.iterdir()] == ["task.md"]  # 画像は見せない
    assert "http" not in (asked / "task.md").read_text("utf-8").replace(BASE, "")
    args = ["export", "--data", str(play.site.data), play.site.name]
    assert cli.main(args) == 0
    [out] = play.site.home.glob("exports/*.md")
    assert "食い違う文: `/item` の「受付は 10 時から」" in out.read_text("utf-8")


@pytest.mark.parametrize(
    "bad",
    [
        conflict(("003", "受付は 9 時から"), ("004", "受付は 11 時から")),  # 無い文
        conflict(("003", "受付は 9 時から"), ("009", "受付は 10 時から")),  # 無い画面
        conflict(("003", "受付は 9 時から")),
        conflict(severity="huge"),
    ],
)
def test_made_up_quotes_are_refused(play, bad):
    review = play([bad, conflict()])
    assert len(review.core.compare_requests) == 2 and len(review.state["findings"]) == 1
    review = play([bad, bad])
    assert review.state["status"] == "done" and review.state["findings"] == []
    assert "2 回とも" in ids(review.page)[0]["unseen"]["compare"]


def test_whether_the_words_are_still_there_is_told(play):
    play([conflict()])

    def gone(data):
        for item in data["known"]:
            item["state"] = "gone"
        return data

    review = play([], site=pages(item="受付は 9 時から。"), check=checked(gone))
    assert "003「受付は9時から」（今もある） / 004「受付は 10 時から」（今は無い）" in last_task(
        review
    )
    assert [e["id"] for e in review.state["diff"]["fixed"]] == ["K1"]


def test_hidden_screens_are_not_compared(play):
    play([conflict()])
    review = play([], only=SiteSettings(hide=("/about",)))
    text = (review.core.compare_requests[0].workdir / "task.md").read_text("utf-8")
    assert "受付は 10 時から" in text and "受付は 9 時から" not in text
    assert "受付は9時から" not in last_task(review)


def test_long_text_is_cut_and_told(play, tmp_path):
    review = play([], site=pages(about="あ" * (PAGE + 1)))
    assert ids(review.page)[0]["unseen"]["compare_cut"] == ["003"]
    texts, cut = shown(review.mat)
    assert isinstance(review.mat, Material) and len(texts["003"]) == PAGE and cut == ["003"]
    assert read_json(review.home / "review.json")["compare"]["done"]
