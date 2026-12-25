from site_review.signals import looks_like_html, parse_robots, parse_sitemap


def test_longest_rule_wins_and_allow_wins_ties():
    robots = parse_robots(
        "User-agent: other\nDisallow: /\n\nUser-agent: a\nUser-agent: *\n"
        "Disallow: /private\nAllow: /private/open\nDisallow: /*.php$\nDisallow: /same\nAllow: /same\n"
        "Sitemap: https://e.com/s.xml"
    )
    assert robots.allows("https://e.com/")
    assert not robots.allows("https://e.com/private/x")
    assert robots.allows("https://e.com/private/open/x")
    assert not robots.allows("https://e.com/a.php")
    assert robots.allows("https://e.com/a.php?x=1")
    assert robots.allows("https://e.com/same")
    assert robots.sitemaps == ("https://e.com/s.xml",)
    assert not robots.malformed


def test_robots_without_a_group_is_malformed():
    assert parse_robots("UserAgent: *\nDisallow: /a").malformed
    assert not parse_robots("").malformed
    assert not parse_robots("# comment only").malformed


def test_sitemap():
    assert parse_sitemap(
        "<urlset><url><loc> https://e.com/a?x=1&amp;y=2 </loc></url></urlset>"
    ) == (
        False,
        ["https://e.com/a?x=1&y=2"],
    )
    assert parse_sitemap("<sitemapindex><loc><![CDATA[https://e.com/1.xml]]></loc>") == (
        True,
        ["https://e.com/1.xml"],
    )


def test_html_served_instead_of_a_text_file():
    assert looks_like_html("text/html; charset=utf-8", "")
    assert looks_like_html("text/plain", "\n<!DOCTYPE html><html>")
    assert not looks_like_html("text/plain", "User-agent: *")
