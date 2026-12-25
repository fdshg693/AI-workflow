import json

import pytest
from site_review import cli
from site_review.store import Site, write_json


@pytest.fixture
def site(tmp_path):
    site = Site("s", tmp_path)
    site.update(start="http://localhost/")
    for id_, count in (("20260101-000000", 1), ("20260102-000000", 3)):
        home = site.home / "reviews" / id_
        findings = [{"no": n, "problem": f"問題 {n}"} for n in range(1, count + 1)]
        write_json(home / "review.json", {"findings": findings})
        (home / "report.html").write_text("", encoding="utf-8")
    # レポートの前に落ちた評価は、最後でも選ばない
    write_json(site.home / "reviews" / "20260103-000000" / "review.json", {"findings": []})
    return site


def run(site, *args):
    return cli.main(["feedback", "--data", str(site.data), "s", *args])


def saved(site, id_="20260102-000000"):
    path = site.home / "reviews" / id_ / "feedback.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def test_verdicts_go_to_the_last_report(site, capsys):
    assert run(site, "1=当たり", "3=外れ: 本文: 3 行目にある", "--note", "細かすぎる") == 0
    data = saved(site)
    assert data["verdicts"]["1"]["verdict"] == "hit"
    assert data["verdicts"]["3"]["reason"] == "本文: 3 行目にある"
    assert data["notes"][0]["text"] == "細かすぎる"
    out = capsys.readouterr().out
    assert "1. [当たり] 問題 1" in out and "2. [まだ] 問題 2" in out and "細かすぎる" in out


def test_later_verdict_replaces_and_others_stay(site):
    run(site, "1=当たり", "2＝好み")
    run(site, "1=好みの問題：理由")
    verdicts = saved(site)["verdicts"]
    assert (verdicts["1"]["verdict"], verdicts["1"]["reason"]) == ("taste", "理由")
    assert verdicts["2"]["verdict"] == "taste"


def test_older_review(site):
    assert run(site, "1=外れ", "--review", "20260101-000000") == 0
    assert saved(site) is None and saved(site, "20260101-000000")


@pytest.mark.parametrize(
    "args",
    [
        ("1=当たり", "9=外れ"),
        ("1=当たり", "1=外れ"),
        ("1=たぶん",),
        ("1",),
        ("1=当たり", "--note", " "),
        ("1=当たり", "--review", "../x"),
    ],
)
def test_mistakes_write_nothing(site, args):
    assert run(site, *args) == 2
    assert saved(site) is None


def test_listing_writes_nothing(site):
    assert run(site) == 0
    assert saved(site) is None


def test_no_report(tmp_path):
    empty = Site("s", tmp_path)
    empty.update(start="http://localhost/")
    assert run(empty) == 2
