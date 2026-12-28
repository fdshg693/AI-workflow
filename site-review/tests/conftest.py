import pytest
from site_review.crawl import Crawler, default_settings
from site_review.store import Site

BASE = "http://localhost:1"


class FakeBrowser:
    """``pages`` は URL → リンク先の一覧か、visit の結果への上書き。"""

    def __init__(self, pages, http=None):
        self.pages = pages
        self.responses = http or {}
        self.visited = []
        self.shots = []
        self.current = ""

    def visit(self, url, settle):
        self.visited.append(url)
        page = self.pages.get(url, {"status": 404})
        page = {"links": page} if isinstance(page, list) else dict(page)
        if "error" in page:
            return page
        links = [
            link if isinstance(link, dict) else {"url": link} for link in page.pop("links", [])
        ]
        result = {
            "url": url,
            "response_url": url,
            "status": 200,
            "content_type": "text/html",
            "title": "共通のタイトル",
            "description": "",
            "headings": [],
            "text": url,
            "states": [],
            "forms": 0,
            "hash_routes": 0,
            "has_password": False,
            "settled": True,
            "errors": [],
            "skeleton": [url],
        } | page
        result["links"] = [
            {"text": "", "kind": "a", "region": "main", "visible": True, "first_view": True} | link
            for link in links
        ]
        self.current = result["url"]
        return result

    def shoot(self, directory):
        directory.mkdir(parents=True, exist_ok=True)
        for view in ("desktop", "mobile"):
            (directory / f"{view}.jpg").write_bytes(b"x")
        self.shots.append(self.current)
        view = {"height": 800, "overflow_x": 0, "overflowing": [], "cut": False}
        return {"url": self.current, "views": {"desktop": view, "mobile": view}}

    def check(self, links, interval):
        return {
            url: self.http(url) | {"status": 200} | self.responses.get(url, {}) for url in links
        }

    def http(self, url):
        default = {"status": 404, "content_type": "text/html", "body": ""}
        return {"url": url} | default | self.responses.get(url, {})


@pytest.fixture(autouse=True)
def isolated(request, monkeypatch, tmp_path_factory):
    """端末の本物の設定と記録を読み書きしない。"""
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("SITE_REVIEW_CONFIG", str(home / "none.toml"))
    monkeypatch.setenv("SITE_REVIEW_DATA", str(home / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    if not request.node.get_closest_marker("browser"):  # playwright-cli はホームのブラウザを使う
        for name in ("HOME", "USERPROFILE", "LOCALAPPDATA"):
            monkeypatch.setenv(name, str(home))


@pytest.fixture
def crawl(tmp_path):
    site = Site("t", tmp_path)

    def start(browser, run=None, logged_in=False, scope="/", start=f"{BASE}/", **settings):
        run = run or site.new_run(start, scope, default_settings(start) | settings)
        crawler = Crawler(site, run, browser, logged_in, log=lambda _: None, sleep=lambda _: None)
        return crawler.crawl()

    start.site = site
    start.fake = FakeBrowser
    return start
