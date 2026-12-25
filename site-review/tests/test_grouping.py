from site_review.grouping import group

BASE = "https://e.com"
POST = ["h1", ">article", ">article>p", ">aside"]
LIST = ["h1", "h2", ">ul", ">ul>li", ">form"]


def test_ids_and_queries_are_one_type():
    result = group([f"{BASE}/c/{n}" for n in range(3)] + [f"{BASE}/i?id=a", f"{BASE}/i?id=b"], {})
    assert set(result.values()) == {"/c/:id", "/i?id"}


def test_named_siblings_are_grouped_only_after_similar_samples():
    urls = [f"{BASE}/", f"{BASE}/posts/"] + [f"{BASE}/posts/{c * 3}/" for c in "abcdefgh"]
    assert len(set(group(urls, {}).values())) == len(urls)

    result = group(urls, {url: POST for url in urls[2:5]} | {urls[0]: LIST, urls[1]: LIST})
    assert {result[url] for url in urls[2:]} == {"/posts/*"}
    assert result[urls[0]] == "/"
    assert result[urls[1]] == "/posts/"


def test_different_siblings_stay_separate():
    urls = [f"{BASE}/{name}" for name in ("about", "price", "blog", "help", "jobs", "news", "team")]
    skeletons = {urls[0]: POST, urls[1]: LIST, urls[2]: [">canvas"], urls[3]: [">video", "h3"]}
    assert len(set(group(urls, skeletons).values())) == len(urls)


def test_one_different_page_is_kept_apart():
    urls = [f"{BASE}/p/{c * 3}" for c in "abcdefghij"]
    result = group(urls, {url: POST for url in urls[:4]} | {urls[4]: LIST})
    assert result[urls[4]] == "/p/eee"
    assert {result[url] for url in urls if url != urls[4]} == {"/p/*"}


def test_one_template_at_several_depths():
    urls = [f"{BASE}/s/{a}/x/{b * 3}/" for a in ("one", "two", "three") for b in "abc"]
    result = group(urls, {url: POST for url in urls[::3]})
    assert set(result.values()) == {"/s/*"}
