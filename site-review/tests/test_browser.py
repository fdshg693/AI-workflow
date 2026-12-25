"""実際のブラウザでの確認。``pytest -m browser`` で実行する（playwright-cli が要る。課金は無い）。"""

import http.server
import shutil
import threading

import pytest
from site_review.browser import Browser
from site_review.crawl import Crawler, default_settings
from site_review.store import Site
from site_review.summary import summarize

pytestmark = [
    pytest.mark.browser,
    pytest.mark.skipif(not shutil.which("playwright-cli"), reason="playwright-cli が無い"),
]

PAGES = {
    "/": """<title>t</title><main><h1>入口</h1><a href="/q?a=1&b=2%20%26&echo=x">記号</a>
      <a href="/redirect">転送</a><a href="/missing">なし</a><a href="/spa">SPA</a>
      <a href="/wide">広い</a><a href="/dialog">確認</a><a href="/file.zip">ZIP</a>
      <a href="/download">保存</a><a href="/late#x">遅い</a><iframe src="/frame"></iframe>
      <button>押す</button></main>""",
    "/new": "<h1>移動先</h1>",
    "/frame": "<h1>枠の中</h1>",
    "/spa": "<script>setTimeout(() => history.replaceState(null, '', '/'), 50)</script>",
    "/wide": "<h1>広い</h1><div style='width:3000px'>x</div><script>throw new Error('壊れた')</script>",
    "/dialog": "<h1>確認</h1><script>alert(1); confirm('x')</script>",
    "/late": """<h1>遅い</h1><script>setTimeout(() => {
      document.body.insertAdjacentHTML('beforeend', '<a href="/found-late">後から</a>')}, 400)</script>""",
    "/found-late": "<h1>後から</h1>",
}


class Handler(http.server.BaseHTTPRequestHandler):
    seen: list[str] = []

    def do_GET(self):
        self.seen.append(self.path)
        path = self.path.split("?")[0]
        if path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/new")
            self.end_headers()
            return
        found = path in PAGES or path in ("/q", "/file.zip", "/download")
        self.send_response(200 if found else 404)
        if path in ("/file.zip", "/download"):
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", "attachment; filename=a.zip")
        else:
            self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(PAGES.get(path, "<h1>記号</h1>").encode())

    do_HEAD = do_GET

    def log_message(self, *_):
        pass


def test_real_browser(tmp_path):
    Handler.seen = []
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    site = Site("real", tmp_path)
    run = site.new_run(f"{base}/", "/", default_settings(base) | {"settle": 0.6})
    browser = Browser("site-review-test", site.home)
    try:
        browser.open()
        browser.silence_dialogs()
        Crawler(site, run, browser, logged_in=False).crawl()
    finally:
        browser.close()
        server.shutdown()
    assert (run.status, run.reason) == ("done", "")
    assert "/q?a=1&b=2%20%26&echo=x" in Handler.seen
    data = summarize(run)
    ok = {url.removeprefix(base) for url in data["pages"]}
    expected = {"/", "/new", "/frame", "/wide", "/dialog", "/late", "/found-late"}
    assert ok == expected | {"/q?a=1&b=2%20%26&echo=x"}
    assert [item["url"] for item in data["broken"]] == [f"{base}/missing"]
    assert run.aliases[f"{base}/redirect"] == {"to": f"{base}/new", "by": "server"}
    assert run.aliases[f"{base}/spa"] == {"to": f"{base}/", "by": "script"}
    assert run.files[f"{base}/file.zip"]["status"] == 200
    assert f"{base}/download" in run.files
    wide = data["pages"][f"{base}/wide"]
    assert wide["views"]["mobile"]["overflow_x"] > 2000
    assert "壊れた" in wide["errors"][0]["text"]
    assert data["pages"][f"{base}/"]["states"] == ["押す"]
    assert data["pages"][f"{base}/frame"]["embedded"]
    for page in data["pages"].values():
        images = site.run_dir(run.id) / "pages" / page["id"]
        assert len(list(images.glob("*.jpg"))) == 4
