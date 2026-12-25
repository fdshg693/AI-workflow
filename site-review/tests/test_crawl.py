import json

import pytest
from site_review.browser import BrowserError
from site_review.mapview import render, write_map
from site_review.store import StoreError
from site_review.summary import summarize

BASE = "http://localhost:1"
ROOT = f"{BASE}/"
WALL = {"url": "https://accounts.google.com/signin", "has_password": False}


def test_visits_every_page_and_limits_similar_ones(crawl):
    items = [f"{BASE}/item?id={n}" for n in range(6)]
    browser = crawl.fake(
        {ROOT: [f"{BASE}/about", *items], f"{BASE}/about": []} | dict.fromkeys(items, [])
    )
    run = crawl(browser)
    assert run.status == "done"
    assert len(run.candidates) == 8
    assert browser.visited == [ROOT, f"{BASE}/about", *items[:3]]
    data = summarize(run)
    assert {g["label"]: len(g["urls"]) for g in data["groups"]} == {
        "/": 1,
        "/about": 1,
        "/item?id": 6,
    }
    assert data["unopened"] == items[3:]


def test_never_opens_dangerous_disallowed_or_outside_urls(crawl):
    links = [
        f"{BASE}/logout",
        {"url": f"{BASE}/end", "text": "ログアウト"},
        f"{BASE}/private/a",
        "https://other.example/",
        f"{BASE}/a.zip",
    ]
    robots = {
        "status": 200,
        "content_type": "text/plain",
        "body": "User-agent: *\nDisallow: /private",
    }
    http = {f"{BASE}/robots.txt": robots, f"{BASE}/a.zip": {"status": 404}}
    browser = crawl.fake({ROOT: links}, http)
    run = crawl(browser)
    assert browser.visited == [ROOT]
    assert set(run.skipped) == {f"{BASE}/logout", f"{BASE}/end", f"{BASE}/private/a"}
    assert list(run.external) == ["https://other.example/"]
    assert summarize(run)["broken"] == [{"url": f"{BASE}/a.zip", "status": 404, "from": [ROOT]}]


def test_broken_link_among_similar_pages_is_found(crawl):
    items = [f"{BASE}/item?id={n}" for n in range(6)]
    browser = crawl.fake({ROOT: items} | dict.fromkeys(items, []), {items[4]: {"status": 404}})
    data = summarize(crawl(browser))
    assert [item["url"] for item in data["broken"]] == [items[4]]
    assert next(g for g in data["groups"] if g["label"] == "/item?id")["urls"] == [
        url for url in items if url != items[4]
    ]


def test_checks_stay_within_the_limit_of_an_outside_site(crawl):
    root = "https://e.example/"
    items = [f"{root}item?id={n}" for n in range(30)]
    browser = crawl.fake({root: items} | dict.fromkeys(items, []))
    run = crawl(browser, start=root)
    assert run.opened + len(run.checks) == 20


def test_page_limit(crawl):
    browser = crawl.fake({ROOT: [f"{BASE}/{n}/x" for n in "abcdef"]})
    run = crawl(browser, max_pages=3)
    assert len(browser.visited) == 3
    assert summarize(run)["limited"]


def test_redirects_are_recorded_once(crawl):
    target = {"url": f"{BASE}/new", "response_url": f"{BASE}/new"}
    spa = {"url": ROOT}  # 存在しないパスを 200 で返し、画面の中でトップへ移す
    browser = crawl.fake(
        {
            ROOT: [f"{BASE}/old", f"{BASE}/gone", f"{BASE}/new"],
            f"{BASE}/old": target,
            f"{BASE}/gone": spa,
        }
    )
    run = crawl(browser)
    assert run.aliases == {
        f"{BASE}/old": {"to": f"{BASE}/new", "by": "server"},
        f"{BASE}/gone": {"to": ROOT, "by": "script"},
    }
    assert set(run.pages) == {ROOT, f"{BASE}/new"}
    assert browser.shots == [ROOT, f"{BASE}/new"]
    assert summarize(run)["broken"] == []


def test_trailing_slash_is_the_same_page(crawl):
    page = f"{BASE}/a/"
    browser = crawl.fake(
        {
            ROOT: [f"{BASE}/a", page],
            f"{BASE}/a": {"url": page, "response_url": page, "links": [page]},
        }
    )
    run = crawl(browser)
    assert set(run.pages) == {ROOT, page}
    assert summarize(run)["found"] == 2


def test_pages_that_always_move_are_limited_too(crawl):
    chats = {f"{BASE}/c/{n}": {"url": f"{BASE}/c/{n}/b/{n}"} for n in range(9)}
    browser = crawl.fake({ROOT: list(chats)} | chats)
    run = crawl(browser)
    assert len(browser.visited) == 1 + 3
    groups = {g["label"]: (len(g["urls"]), g["opened"]) for g in summarize(run)["groups"]}
    assert groups == {"/": (1, 1), "/c/:id/b/:id": (9, 3)}


def test_redirect_outside_is_not_recorded_as_a_page(crawl):
    browser = crawl.fake({ROOT: [f"{BASE}/go"], f"{BASE}/go": {"url": "https://other.example/x"}})
    run = crawl(browser)
    assert browser.shots == [ROOT]
    assert "https://other.example/x" in run.external


def test_login_required_at_the_start_leaves_no_picture(crawl):
    browser = crawl.fake({ROOT: WALL})
    run = crawl(browser)
    assert run.status == "auth"
    assert browser.shots == []
    assert run.pages == {}


def test_expired_login_stops_and_resumes(crawl):
    pages = {ROOT: [f"{BASE}/a", f"{BASE}/b"], f"{BASE}/a": [], f"{BASE}/b": []}
    browser = crawl.fake(dict(pages))

    def expire(url, settle, visit=browser.visit):
        if url == f"{BASE}/b":
            browser.pages = dict.fromkeys(pages, WALL)
        return visit(url, settle)

    browser.visit = expire
    run = crawl(browser, logged_in=True)
    assert (run.status, set(run.pages)) == ("auth", {ROOT, f"{BASE}/a"})
    assert summarize(run)["broken"] == [] and run.external == {}

    again = crawl.fake(pages)
    run = crawl(again, run=crawl.site.latest(), logged_in=True)
    assert run.status == "done"
    assert again.visited == [f"{BASE}/b"]
    assert len({page["id"] for page in run.pages.values()}) == 3


def test_one_page_that_needs_login_does_not_stop_the_crawl(crawl):
    browser = crawl.fake(
        {ROOT: [f"{BASE}/admin", f"{BASE}/a"], f"{BASE}/admin": WALL, f"{BASE}/a": []}
    )
    run = crawl(browser, logged_in=True)
    assert run.status == "done"
    assert run.pages[f"{BASE}/admin"]["state"] == "auth"
    assert f"{BASE}/a" in run.pages


@pytest.mark.parametrize("status", [429, 503])
def test_stops_when_the_site_pushes_back(crawl, status):
    browser = crawl.fake({ROOT: [f"{BASE}/a", f"{BASE}/b"], f"{BASE}/a": {"status": status}})
    assert crawl(browser).status == "blocked"
    assert browser.visited == [ROOT, f"{BASE}/a"]


def test_robots_server_error_means_no_crawl(crawl):
    browser = crawl.fake({ROOT: []}, {f"{BASE}/robots.txt": {"status": 500}})
    assert crawl(browser).status == "blocked"
    assert browser.visited == []


def test_html_robots_and_sitemap_are_ignored(crawl):
    html = {"status": 200, "content_type": "text/html", "body": "<!doctype html><loc>/x</loc>"}
    browser = crawl.fake({ROOT: []}, {f"{BASE}/robots.txt": html, f"{BASE}/sitemap.xml": html})
    run = crawl(browser)
    assert (run.sitemap, run.warnings, run.robots["found"]) == ([], [], False)


def test_sitemap_of_the_published_site_works_locally(crawl):
    body = "<urlset><loc>https://www.example.com/</loc><loc>https://www.example.com/lonely</loc></urlset>"
    xml = {"status": 200, "content_type": "application/xml", "body": body}
    browser = crawl.fake({ROOT: [], f"{BASE}/lonely": []}, {f"{BASE}/sitemap.xml": xml})
    data = summarize(crawl(browser))
    assert data["orphans"] == [f"{BASE}/lonely"]
    assert next(g for g in data["groups"] if g["label"] == "/lonely")["depth"] is None


def test_one_browser_failure_does_not_stop_the_crawl(crawl):
    browser = crawl.fake({ROOT: [f"{BASE}/a", f"{BASE}/b"], f"{BASE}/b": []})
    normal = browser.shoot

    def shoot(directory):
        if browser.current == f"{BASE}/a":
            raise BrowserError("落ちた")
        return normal(directory)

    browser.pages[f"{BASE}/a"] = []
    browser.shoot = shoot
    assert crawl(browser).status == "done"
    states = {url: page["state"] for url, page in crawl.site.latest().pages.items()}
    assert states == {ROOT: "ok", f"{BASE}/a": "error", f"{BASE}/b": "ok"}


def test_repeated_failures_stop_the_crawl(crawl):
    urls = [f"{BASE}/{name}" for name in "abcde"]
    browser = crawl.fake({ROOT: urls} | {url: {"error": "接続できない"} for url in urls})
    run = crawl(browser)
    assert run.status == "error"
    assert browser.visited == [ROOT, *urls[:3]]


def test_pictures_are_dropped_when_the_page_moves_while_shooting(crawl):
    browser = crawl.fake({ROOT: []})
    normal = browser.shoot
    browser.shoot = lambda d: normal(d) | {"url": "https://accounts.google.com/"}
    run = crawl(browser)
    assert run.pages[ROOT]["views"] == {}
    assert list(crawl.site.home.rglob("*.jpg")) == []


def test_names_do_not_use_a_shared_title_or_heading(crawl):
    same = [{"level": 1, "text": "ロゴ"}]
    names = {"a": "設定", "b": "履歴", "c": ""}
    links = [{"url": f"{BASE}/{key}", "text": text} for key, text in names.items()]
    pages = {ROOT: {"links": links, "headings": same}}
    pages |= {f"{BASE}/{key}": {"headings": same} for key in names}
    data = summarize(crawl(crawl.fake(pages)))
    assert [data["names"][f"{BASE}/{key}"] for key in names] == ["設定", "履歴", "/c"]


def test_map_escapes_text_of_the_site(crawl):
    bad = "</script><script>alert(1)</script>"
    run = crawl(crawl.fake({ROOT: {"title": bad, "headings": [{"level": 1, "text": bad}]}}))
    html = render(run, "x")
    assert bad not in html
    data = html.split('type="application/json">', 1)[1].split("</script>", 1)[0]
    assert json.loads(data)["pages"][ROOT]["name"] == bad
    assert write_map(crawl.site, run).is_file()


def test_site_record_survives_a_second_run(crawl):
    first = crawl(crawl.fake({ROOT: [f"{BASE}/a"], f"{BASE}/a": []}))
    second = crawl(crawl.fake({ROOT: {"text": "変わった"}}))
    pages = crawl.site.record()["pages"]
    assert pages[ROOT]["first_run"] == first.id
    assert pages[ROOT]["last_run"] == second.id
    assert pages[f"{BASE}/a"]["last_run"] == first.id


def test_lock(crawl):
    with crawl.site.lock(), pytest.raises(StoreError), crawl.site.lock():
        pass
