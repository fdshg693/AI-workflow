"""robots.txt と sitemap.xml を読む。どちらも外部の文字列なので、壊れていても落ちない。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from html import unescape
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Robots:
    """``User-agent: *`` の規則。最長一致で、同じ長さなら許可が勝つ（RFC 9309）。"""

    rules: tuple[tuple[bool, str], ...] = ()
    sitemaps: tuple[str, ...] = ()
    malformed: bool = False  # 中身があるのに、User-agent の群が 1 つも無い

    def allows(self, url: str) -> bool:
        parts = urlsplit(url)
        target = parts.path + (f"?{parts.query}" if parts.query else "")
        best = (-1, True)
        for allow, pattern in self.rules:
            regex = ".*".join(re.escape(piece) for piece in pattern.rstrip("$").split("*"))
            if re.match(regex + ("$" if pattern.endswith("$") else ""), target):
                best = max(best, (len(pattern), allow))
        return best[1]


@dataclass
class _Group:
    agents: list[str] = field(default_factory=list)
    rules: list[tuple[bool, str]] = field(default_factory=list)


def parse_robots(text: str) -> Robots:
    groups: list[_Group] = []
    sitemaps = []
    lines = [line.split("#", 1)[0].strip() for line in text.lstrip("\ufeff").splitlines()]
    open_agents = False
    for line in filter(None, lines):
        key, _, value = (part.strip() for part in line.partition(":"))
        key = key.lower()
        if key == "user-agent":
            if not open_agents:
                groups.append(_Group())
            groups[-1].agents.append(value.lower())
            open_agents = True
        elif key == "sitemap":
            sitemaps.append(value)
        elif key in ("allow", "disallow"):
            open_agents = False
            if groups and value:
                groups[-1].rules.append((key == "allow", value))
    rules = tuple(rule for group in groups if "*" in group.agents for rule in group.rules)
    return Robots(rules, tuple(sitemaps), malformed=any(lines) and not groups)


def parse_sitemap(text: str) -> tuple[bool, list[str]]:
    """``(索引か, <loc> の一覧)``。XML パーサは使わない（外部の XML の実体展開を避ける）。"""
    locs = re.findall(r"<loc>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</loc>", text, re.S | re.I)
    return "<sitemapindex" in text.lower(), [unescape(loc.strip()) for loc in locs]


def looks_like_html(content_type: str, body: str) -> bool:
    head = body.lstrip("\ufeff \r\n\t")[:200].lower()
    return "text/html" in content_type.lower() or head.startswith(("<!doctype html", "<html"))
