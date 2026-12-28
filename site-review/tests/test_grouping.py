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


def test_features_right_under_the_top_stay_separate_even_if_alike():
    names = ("memory", "maps", "skills", "sets", "projects", "actions", "schedules")
    urls = [f"{BASE}/{name}" for name in names] + [f"{BASE}/guide/{name}" for name in names]
    result = group(urls, dict.fromkeys(urls, POST))
    assert {result[url] for url in urls[:7]} == {f"/{name}" for name in names}
    assert {result[url] for url in urls[7:]} == {"/guide/*"}


def test_children_of_different_directories_are_not_siblings():
    urls = [f"{BASE}/{a * 3}/{b * 3}" for a in "abcde" for b in "vwxyz"]
    result = group(urls, dict.fromkeys(urls[::5], POST))
    assert len(set(result.values())) == len(urls)


def test_many_posts_right_under_the_top_are_grouped():
    urls = [f"{BASE}/post-{a}{b}/" for a in "abcde" for b in "vwxyz"]
    assert set(group(urls, dict.fromkeys(urls[:3], POST)).values()) == {"/*"}


def test_many_pages_of_one_shape_do_not_decide_for_the_others():
    chats = [f"{BASE}/c/{n}" for n in range(20)]
    others = [f"{BASE}/{name}" for name in ("about", "price", "blog", "help", "jobs", "news")]
    skeletons = dict.fromkeys(chats, POST) | {others[0]: LIST, others[1]: [">canvas", "h3"]}
    result = group(chats + others, skeletons)
    assert {result[url] for url in chats} == {"/c/:id"}
    assert len({result[url] for url in others}) == len(others)


def test_one_template_at_several_depths():
    urls = [f"{BASE}/s/{a}/x/{b * 3}/" for a in ("one", "two", "three") for b in "abc"]
    result = group(urls, {url: POST for url in urls[::3]})
    assert set(result.values()) == {"/s/*"}
