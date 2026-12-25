"""巡回の記録から、地図に載せる内容を計算する。"""

from __future__ import annotations

from collections import Counter, defaultdict, deque

from site_review.crawl import types_of
from site_review.store import Run

COMMON = 0.6  # 開いたページのこの割合以上にあるリンクは、共通メニューとみなす
MIN_PAGES_FOR_COMMON = 4


def resolve(run: Run, url: str) -> str:
    seen = set()
    while url in run.aliases and url not in seen:
        seen.add(url)
        url = run.aliases[url]["to"]
    return url


def page_names(run: Run, known: list[str]) -> dict[str, str]:
    """見出し、そこへのリンクの表示名、パスの順。多くのページで同じ見出しは名前に使わない。

    入口だけは、リンクの表示名が「戻る」などになりやすいので、見出しが無ければタイトルを使う。
    """
    texts: dict[str, Counter] = defaultdict(Counter)
    ok = {url: page for url, page in run.pages.items() if page["state"] == "ok"}
    for page in ok.values():
        for link in page["links"]:
            if link["text"]:
                texts[resolve(run, link["url"])][link["text"]] += 1
    first = {
        url: next((h["text"] for h in page["headings"] if h["text"]), "")
        for url, page in ok.items()
    }
    repeated = Counter(first.values())
    names = {}
    for url in known:
        heading = first.get(url, "")
        if heading and repeated[heading] > max(1, len(ok) // 3):
            heading = ""
        if not heading and url == resolve(run, run.start) and url in ok:
            heading = ok[url]["title"]
        linked = texts[url].most_common(1)
        path = url.split("/", 3)[-1]
        names[url] = heading or (linked[0][0] if linked else "") or f"/{path}"
    return names


def depths(run: Run) -> dict[str, int]:
    """入口から何回の移動で着けるか。開いたページのリンクだけで数える。"""
    start = resolve(run, run.start)
    result = {start: 0}
    queue = deque([start])
    while queue:
        url = queue.popleft()
        for link in run.pages.get(url, {}).get("links", []):
            target = resolve(run, link["url"])
            if target not in result:
                result[target] = result[url] + 1
                queue.append(target)
    return result


def _types(run: Run) -> dict[str, str]:
    """型。開くと必ず別の型へ移るもの（/c/<ID> → /c/<ID>/b/<ID>）は、移動先に入れる。"""
    types = types_of(run)
    every = types_of(run, aliases=True)
    opened = {types[url] for url in run.pages if url in types}
    targets: dict[str, set[str]] = defaultdict(set)
    for url in run.aliases:
        if (target := resolve(run, url)) in types and target != resolve(run, run.start):
            targets[every[url]].add(types[target])
    moved = {a: next(iter(b)) for a, b in targets.items() if len(b) == 1 and a not in opened}
    return {url: moved.get(label, label) for url, label in types.items()}


def summarize(run: Run) -> dict:
    # 開く前に壊れていると分かったページは、似た画面の数に入れない
    types = {u: label for u, label in _types(run).items() if run.checks.get(u, 0) < 400}
    known = list(types)
    names = page_names(run, known)
    depth = depths(run)
    ok = {url: page for url, page in run.pages.items() if page["state"] == "ok"}

    linked_from: dict[str, set[str]] = defaultdict(set)
    framed: set[str] = set()
    clicked: set[str] = set()
    for url, page in ok.items():
        for link in page["links"]:
            target = resolve(run, link["url"])
            if target != url:
                linked_from[target].add(url)
                (framed if link["kind"] == "frame" else clicked).add(target)
    enough = len(ok) >= MIN_PAGES_FOR_COMMON
    common = [u for u in known if enough and len(linked_from[u]) >= len(ok) * COMMON]

    pages = {}
    for url, page in ok.items():
        links = [
            {key: link[key] for key in ("text", "region", "kind", "visible", "first_view")}
            | {"url": link["url"], "to": resolve(run, link["url"])}
            for link in page["links"]
        ]
        pages[url] = {
            key: page[key]
            for key in ("id", "title", "description", "status", "headings", "views", "errors")
        } | {
            "states": page["states"],
            "settled": page["settled"],
            "name": names[url],
            "depth": depth.get(url),
            "links": links,
            "from": sorted(linked_from[url]),
            "embedded": url in framed and url not in clicked,
            "dead_end": not any(link["to"] in types and link["to"] != url for link in links),
        }

    members: dict[str, list[str]] = defaultdict(list)
    for url, label in types.items():
        members[label].append(url)
    groups = []
    for label, group in members.items():
        opened = [url for url in group if url in ok]
        reach = [depth[url] for url in group if url in depth]
        groups.append(
            {
                "label": label,
                "name": names[(opened or group)[0]],
                "urls": sorted(group, key=lambda url: url not in ok),
                "opened": len(opened),
                "depth": min(reach, default=None),
                "states": sorted({run.pages[u]["state"] for u in group if u in run.pages}),
            }
        )
    groups.sort(key=lambda g: (g["depth"] is None, g["depth"] or 0))

    edges = Counter()
    for url, page in pages.items():
        for target in {link["to"] for link in page["links"]}:
            if target in types and types[target] != types[url]:
                edges[types[url], types[target]] += 1

    statuses = run.checks | {u: page.get("status") or 0 for u, page in run.pages.items()}
    broken = [
        {"url": url, "status": status, "from": sorted(linked_from[url])}
        for url, status in statuses.items()
        if status >= 400
    ]
    moved = [
        {"url": url, "to": alias["to"], "by": alias["by"], "from": sorted(_sources(run, url))}
        for url, alias in run.aliases.items()
        if url.rstrip("/") != alias["to"].rstrip("/")
    ]
    failed = [
        {"url": url, "state": page["state"], "reason": page.get("reason", "")}
        for url, page in run.pages.items()
        if page["state"] in ("auth", "error")
    ]
    unopened = [url for url in known if url not in run.pages]
    return {
        "site": run.start,
        "scope": run.scope,
        "run": run.id,
        "status": run.status,
        "reason": run.reason,
        "seconds": round(run.seconds),
        "settings": run.settings,
        "warnings": run.warnings,
        "names": names,
        "pages": pages,
        "groups": groups,
        "edges": [[a, b, count] for (a, b), count in edges.items()],
        "common": common,
        "found": len(known),
        "broken": broken,
        "moved": moved,
        "failed": failed,
        "orphans": [
            u
            for u in run.sitemap
            if resolve(run, u) in types and not linked_from[resolve(run, u)] and u != run.start
        ],
        "has_sitemap": bool(run.sitemap),
        "unopened": unopened,
        "limited": run.opened >= run.settings["max_pages"] and bool(unopened),
        "skipped": run.skipped,
        "external": run.external,
        "files": run.files,
        "hash_routes": sum(page["hash_routes"] for page in ok.values()),
    }


def _sources(run: Run, url: str) -> set[str]:
    return {
        page_url
        for page_url, page in run.pages.items()
        for link in page.get("links", [])
        if link["url"] == url
    }
