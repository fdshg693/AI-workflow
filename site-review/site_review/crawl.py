"""巡回。同じオリジンのページを開き、リンク・事実・画像を記録する。

移動は ``goto`` だけで、クリックも入力もしない。1 ページごとに保存し、止まっても続きから進める。
"""

from __future__ import annotations

import hashlib
import re
import time
from collections import Counter
from collections.abc import Callable
from typing import Any, Protocol
from urllib.parse import urljoin, urlsplit

from site_review import signals, urls
from site_review.browser import BrowserError
from site_review.grouping import group
from site_review.store import DONE, Run, Site

MAX_CANDIDATES = 5000
MAX_CHILD_SITEMAPS = 3
MAX_ERRORS = 3  # 続けて開けなければ、サイトが落ちているとみなす
MAX_CHECKS = 500
CHECK_BATCH = 15  # 1 回のコマンドの制限時間に収まる数


class Page(Protocol):
    """巡回が使うブラウザの操作。テストでは偽物に差し替える。"""

    def visit(self, url: str, settle: float) -> dict: ...
    def shoot(self, directory: Any) -> dict: ...
    def http(self, url: str) -> dict: ...
    def check(self, links: list[str], interval: float) -> dict[str, dict]: ...


class Stop(Exception):
    """記録を残して止める。"""

    def __init__(self, status: str, reason: str):
        super().__init__(reason)
        self.status = status


def default_settings(start: str) -> dict:
    """外部のサイトでは、相手に負担をかけない上限と間隔にする。"""
    local = urls.is_local(start)
    return {
        "max_pages": 100 if local else 20,
        "per_type": 3,
        "interval": 0.0 if local else 1.0,
        "settle": 2.0,
    }


class Crawler:
    def __init__(
        self,
        site: Site,
        run: Run,
        browser: Page,
        logged_in: bool,
        log: Callable[[str], None] = print,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.site = site
        self.run = run
        self.browser = browser
        self.logged_in = logged_in
        self.log = log
        self.sleep = sleep
        self.last_request = 0.0
        self.errors = 0
        self.robots = signals.Robots()

    # --- 進行 ---

    def crawl(self) -> Run:
        run, began, before = self.run, time.monotonic(), self.run.seconds
        run.status, run.reason = "running", ""
        # 前回ログインが要った・開けなかったページは、もう一度試す
        run.pages = {u: p for u, p in run.pages.items() if p["state"] not in ("auth", "error")}
        try:
            self._prepare()
            while url := self._next():
                try:
                    self._open(url)
                except BrowserError as exc:  # 1 ページの失敗では、全体を止めない
                    self._on_error(url, {"id": "", "url": url}, {"error": str(exc)})
                run.seconds = before + time.monotonic() - began
                self.site.save(run)
            self._check_rest()
            run.status = DONE
        except Stop as exc:
            run.status, run.reason = exc.status, str(exc)
        except KeyboardInterrupt:
            run.status, run.reason = "interrupted", "中断しました"
        except BrowserError as exc:
            run.status, run.reason = "error", str(exc)
        run.seconds = before + time.monotonic() - began
        self.site.save(run)
        self.site.merge(run)
        return run

    def _wait(self) -> None:
        rest = self.run.settings["interval"] - (time.monotonic() - self.last_request)
        if self.last_request and rest > 0:
            self.sleep(rest)

    def _http(self, url: str) -> dict:
        self._wait()
        try:
            result = self.browser.http(url)
        finally:
            self.last_request = time.monotonic()
        if result.get("status") in (429, 503):
            raise Stop("blocked", f"サイトが {result['status']} を返しました: {url}")
        return result

    # --- 最初の偵察 ---

    def _signal(self, url: str) -> str | None:
        """テキストのファイルを読む。無い・HTML・認証へ移るものは None。"""
        result = self._http(url)
        if result.get("status") != 200 or urls.origin(result["url"]) != urls.origin(url):
            return None
        if signals.looks_like_html(result["content_type"], result["body"]):
            return None
        return result["body"]

    def _prepare(self) -> None:
        run = self.run
        if run.prepared:
            self.robots = signals.parse_robots(run.robots.get("text", ""))
            return
        base = urls.origin(run.start)
        result = self._http(base + "/robots.txt")
        if result.get("status", 0) >= 500:
            raise Stop("blocked", f"robots.txt が {result['status']} を返しました。巡回しません")
        text = ""
        if result.get("status") == 200 and urls.origin(result["url"]) == base:
            if not signals.looks_like_html(result["content_type"], result["body"]):
                text = result["body"]
        self.robots = signals.parse_robots(text)
        run.robots = {"found": bool(text), "text": text}
        if self.robots.malformed:
            run.settings["max_pages"] = max(1, run.settings["max_pages"] // 2)
            run.warnings.append(
                "robots.txt の書式を読めませんでした。制限が無いとは言えないので、上限を半分にしました"
            )
        self._read_sitemaps(base)
        run.candidates = {run.start: "start"} | run.candidates
        run.prepared = True
        self.site.save(run)

    def _read_sitemaps(self, base: str) -> None:
        run = self.run

        def local(url: str) -> str:
            # 公開用のオリジンが書かれた sitemap を、手元で動かした版でも使えるようにする
            parts = urlsplit(urljoin(base + "/", url))
            return base + parts.path + (f"?{parts.query}" if parts.query else "")

        sources = [local(url) for url in self.robots.sitemaps[:MAX_CHILD_SITEMAPS]]
        sources = list(dict.fromkeys([*sources, base + "/sitemap.xml"]))
        children: list[str] = []
        found: list[str] = []
        for source in sources:
            if (body := self._signal(source)) is None:
                continue
            index, locs = signals.parse_sitemap(body)
            (children if index else found).extend(locs)
            if index or locs:
                break
        for child in children[:MAX_CHILD_SITEMAPS]:
            found += signals.parse_sitemap(self._signal(local(child)) or "")[1]
        if len(children) > MAX_CHILD_SITEMAPS:
            run.warnings.append(
                f"sitemap が {len(children)} 個に分かれています。最初の {MAX_CHILD_SITEMAPS} 個だけを読みました"
            )
        moved = 0
        for loc in found:
            url = urls.normalize(loc, base + "/")
            if not url:
                continue
            if urls.origin(url) != base:
                if not urls.is_local(base):
                    continue
                url, moved = urls.normalize(local(url)), moved + 1
            if url and urls.in_scope(url, run.start, run.scope) and url not in run.sitemap:
                run.sitemap.append(url)
                self._found(url, "", "sitemap")
        if moved:
            run.warnings.append("sitemap.xml は別のオリジンを指すので、パスだけを使いました")

    # --- 次に開くページ ---

    def _same_page(self, url: str) -> str:
        """末尾の / の有無だけが違う URL を知っていれば、そちらにそろえる。"""
        run = self.run
        base, mark, query = url.partition("?")
        other = (base[:-1] if base.endswith("/") else base + "/") + mark + query
        if url in run.candidates or url in run.aliases or urlsplit(url).path == "/":
            return url
        return other if other in run.candidates or other in run.aliases else url

    def _found(self, url: str, text: str, source: str) -> None:
        run = self.run
        if not urls.in_scope(url, run.start, run.scope):
            run.external.setdefault(url, text)
        elif urls.is_dangerous(url, text):
            run.skipped.setdefault(url, "状態を変えるおそれ")
        elif not self.robots.allows(url):
            run.skipped.setdefault(url, "robots.txt")
        elif urls.is_file(url):
            run.files.setdefault(url, {"status": None, "text": text})
        elif len(run.candidates) >= MAX_CANDIDATES and url not in run.candidates:
            note = f"見つけた URL が {MAX_CANDIDATES} 件を超えたので、残りは記録していません"
            if note not in run.warnings:
                run.warnings.append(note)
        else:
            run.candidates.setdefault(url, source)

    def pending(self) -> list[str]:
        run = self.run
        done = run.pages.keys() | run.aliases.keys() | run.files.keys() | run.skipped.keys()
        return [url for url in run.candidates if url not in done]

    def _next(self) -> str | None:
        run = self.run
        if not (pending := self.pending()):
            return None
        if run.opened >= run.settings["max_pages"]:
            return None
        types = types_of(run, aliases=True)
        opened = Counter()
        moved_to = {alias["to"] for alias in run.aliases.values()}
        for url in run.pages.keys() - moved_to:
            opened[types.get(url)] += 1
        # 別の URL へ移ったものは、元の型と移動先の型の両方で 1 回と数える。
        # 元の型で数えないと、開くたびに移る URL（/c/<ID> → /c/<ID>/b/<ID>）を全部開いてしまう
        for url, alias in run.aliases.items():
            opened.update({types.get(url), types.get(alias["to"])})
        ready = [url for url in pending if opened[types[url]] < run.settings["per_type"]]
        # 見ていない型を優先し、同じなら見つけた順（入口に近い順）
        return min(ready, key=lambda url: opened[types[url]], default=None)

    # --- 1 ページ ---

    def _load(self, url: str) -> dict:
        self._wait()
        try:
            return self.browser.visit(url, self.run.settings["settle"])
        finally:
            self.last_request = time.monotonic()

    def _walled(self, url: str, seen: dict) -> bool:
        return not seen.get("error") and urls.is_auth_wall(
            url, seen["url"], seen["has_password"], seen["status"]
        )

    def _open(self, url: str) -> None:
        run = self.run
        first = not any(page["state"] == "ok" for page in run.pages.values())
        run.opened += 1
        seen = self._load(url)
        if self._walled(url, seen):
            self._on_wall(url, seen, first)
            return
        page = {"id": f"{len(run.pages) + 1:03d}", "url": url, "state": "ok"}
        while any(p["id"] == page["id"] for p in run.pages.values()):
            page["id"] = f"{int(page['id']) + 1:03d}"
        if seen.get("error"):
            self._on_error(url, page, seen)
            return
        self.errors = 0
        status = seen["status"]
        if status in (429, 503):
            raise Stop("blocked", f"サイトが {status} を返しました: {url}")
        if status and status >= 400:
            run.pages[url] = page | {"state": "broken", "status": status, "title": seen["title"]}
            self.log(f"[{run.opened}] {status} {url}")
            return
        if not re.search(r"html", seen["content_type"]):
            run.files[url] = {"status": status, "text": "", "content_type": seen["content_type"]}
            return
        final = urls.normalize(seen["url"]) or url
        if final != url and not self._follow(url, final, seen):
            return
        page["url"] = final
        self._record(final, page, seen)
        self.log(f"[{run.opened}] {final}")

    def _follow(self, url: str, final: str, seen: dict) -> bool:
        """別の URL へ移った。移動先を、このまま記録してよければ True。"""
        run = self.run
        server = (urls.normalize(seen["response_url"]) or url) != url
        run.aliases[url] = {"to": final, "by": "server" if server else "script"}
        self.log(f"[{run.opened}] {url} → {final}")
        self._found(final, "", "redirect")
        return final in run.candidates and final not in run.pages and final not in run.aliases

    def _record(self, url: str, page: dict, seen: dict) -> None:
        run = self.run
        links = []
        for link in seen["links"]:
            target = urls.normalize(link["url"])
            if not target:
                continue
            target = self._same_page(target)
            links.append(link | {"url": target})
            self._found(target, link["text"], link["kind"])
        shots = self.site.run_dir(run.id) / "pages" / page["id"]
        taken = self.browser.shoot(shots)
        if (moved := urls.normalize(taken["url"])) != url:
            # 撮る間に画面が移った。認証の画面などが写りうるので残さない
            for image in shots.glob("*.jpg"):
                image.unlink()
            taken["views"] = {}
            run.warnings.append(
                f"撮影中に別の URL へ移ったので、画像を残していません: {url} → {moved}"
            )
        kept = ("title", "description", "status", "headings", "text", "states", "forms")
        run.pages[url] = (
            page
            | {key: seen[key] for key in kept}
            | {
                "links": links,
                "views": taken["views"],
                "errors": seen["errors"],
                "hash_routes": seen["hash_routes"],
                "settled": seen["settled"],
                "skeleton": seen["skeleton"],
                "fingerprint": hashlib.sha256(seen["text"].encode()).hexdigest()[:16],
            }
        )

    def _on_error(self, url: str, page: dict, seen: dict) -> None:
        run = self.run
        if seen.get("download"):
            run.files[url] = {"status": None, "text": "", "content_type": "download"}
            return
        self.errors += 1
        run.pages[url] = page | {"state": "error", "reason": seen["error"]}
        self.log(f"[{run.opened}] 開けません: {url}: {seen['error']}")
        if url == run.start or self.errors >= MAX_ERRORS:
            raise Stop("error", f"サイトを開けません: {seen['error']}")

    def _on_wall(self, url: str, seen: dict, first: bool) -> None:
        """認証の画面が出た。ログインが切れたのか、そのページだけなのかを見分ける。"""
        run = self.run
        host = urlsplit(seen["url"]).netloc
        if first or url == run.start:
            run.opened -= 1  # ログインのあとで開き直す分
            raise Stop("auth", f"ログインが必要です（{host} へ移りました）")
        if self.logged_in:
            # 開けていたページも認証へ移るなら、ログインが切れている
            known = [u for u, page in run.pages.items() if page["state"] == "ok"]
            for check in dict.fromkeys([known[-1], run.start]):
                if self._walled(check, self._load(check)):
                    run.opened -= 1
                    raise Stop("auth", "ログインが切れました")
        run.pages[url] = {"id": "", "url": url, "state": "auth", "reason": host}
        self.log(f"[{run.opened}] ログインが必要: {url}")

    # --- 開かなかったもの ---

    def _check_rest(self) -> None:
        """ファイルと、似ているので開かなかったページの、HTTP の状態だけを確かめる。

        まとめたページの中に壊れたリンクが隠れるのを防ぐ。外部のサイトでは、開いた数と合わせて上限に収める。
        """
        run = self.run
        rest = [url for url in [*run.files, *self.pending()] if url not in run.checks]
        rest = [url for url in rest if (run.files.get(url) or {}).get("status") is None]
        limit = MAX_CHECKS
        if not urls.is_local(run.start):
            limit = max(0, run.settings["max_pages"] - run.opened - len(run.checks))
        rest = rest[:limit]
        for begin in range(0, len(rest), CHECK_BATCH):
            self._wait()
            batch = rest[begin : begin + CHECK_BATCH]
            results = self.browser.check(batch, run.settings["interval"])
            self.last_request = time.monotonic()
            for url, result in results.items():
                status = result.get("status")
                if status in (429, 503):
                    raise Stop("blocked", f"サイトが {status} を返しました: {url}")
                # HEAD を受け付けない・認証へ移るものは、分からないままにする
                moved = urls.origin(result.get("url") or url) != urls.origin(url)
                if status and not moved and status not in (401, 403, 405, 501):
                    run.checks[url] = status
                    if url in run.files:
                        run.files[url] |= {"status": status, "content_type": result["content_type"]}
            self.site.save(run)


def types_of(run: Run, aliases: bool = False) -> dict[str, str]:
    """HTML のページの URL → 型。別の URL へ移ったものは、``aliases`` のときだけ含める。"""
    known = [
        url
        for url in dict.fromkeys([*run.candidates, *run.pages])
        if (aliases or url not in run.aliases) and url not in run.files and url not in run.skipped
    ]
    skeletons = {u: p["skeleton"] for u, p in run.pages.items() if p["state"] == "ok"}
    return group(known, skeletons)
