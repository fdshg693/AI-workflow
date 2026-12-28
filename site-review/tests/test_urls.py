import pytest
from site_review import urls


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("HTTP://Example.com:80/a#top", "http://example.com/a"),
        ("https://example.com", "https://example.com/"),
        ("https://example.com/docs/index.html", "https://example.com/docs/"),
        ("https://example.com/a?utm_source=x&id=1&gclid=2", "https://example.com/a?id=1"),
        ("https://example.com/a?q=1&r=%26%20b", "https://example.com/a?q=1&r=%26%20b"),
        ("mailto:a@example.com", None),
        ("https://example.com:bad/", None),
    ],
)
def test_normalize(raw, expected):
    assert urls.normalize(raw) == expected


def test_scope_matches_whole_segments():
    start = "https://example.com/docs/"
    assert urls.in_scope("https://example.com/docs/a", start, "/docs")
    assert urls.in_scope("https://example.com/docs", start, "/docs")
    assert not urls.in_scope("https://example.com/docs2", start, "/docs")
    assert not urls.in_scope("https://other.example/docs/a", start, "/docs")
    assert urls.in_scope("https://example.com/", start, "/")


@pytest.mark.parametrize(
    ("url", "text", "expected"),
    [
        ("https://e.com/logout", "", True),
        ("https://e.com/users/sign_out", "", True),
        ("https://e.com/oauth2/start", "", True),
        ("https://e.com/x?action=%64elete", "", True),
        ("https://e.com/session/end", "ログアウト", True),
        ("https://e.com/guide", "ログアウトの方法", False),
        ("https://e.com/catalog", "", False),
    ],
)
def test_dangerous(url, text, expected):
    assert urls.is_dangerous(url, text) is expected


@pytest.mark.parametrize(
    ("requested", "final", "password", "status", "expected"),
    [
        ("https://e.com/a", "https://accounts.google.com/v3/signin", False, 200, True),
        ("https://e.com/a", "https://e.com/oauth2/start?rd=a", False, 200, True),
        ("https://e.com/a", "https://e.com/login.html", False, 200, True),
        ("https://e.com/a", "https://e.com/welcome", True, 200, True),
        ("https://e.com/a", "https://e.com/a", False, 401, True),
        ("https://e.com/a", "https://e.com/b", False, 200, False),
        # ログインの画面そのものを開いたときは、ふつうのページ
        ("https://e.com/login", "https://e.com/login", True, 200, False),
        ("https://e.com/a", "https://e.com/author/x", False, 200, False),
    ],
)
def test_auth_wall(requested, final, password, status, expected):
    assert urls.is_auth_wall(requested, final, password, status) is expected


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://e.com/c/123/edit", "/c/:id/edit"),
        ("https://e.com/c/3f2b8c1e-1111-4222-8333-444455556666", "/c/:id"),
        ("https://e.com/c/V1StGXR8Z5jdHi6Bmy", "/c/:id"),
        ("https://e.com/item.html?id=p1&b=2", "/item.html?b&id"),
        ("https://e.com/models/gpt-5-mini", "/models/gpt-5-mini"),
        ("https://e.com/internationalization", "/internationalization"),
        ("https://e.com/facade", "/facade"),
    ],
)
def test_shape(url, expected):
    assert urls.shape(url) == expected


@pytest.mark.parametrize("name", ["../x", "a b", "", ".hidden", "a&b", "a/b", "x."])
def test_unsafe_names_are_rejected(name):
    assert not urls.valid_name(name)


def test_site_name_is_a_valid_name():
    assert urls.site_name("http://localhost:8080/a") == "localhost-8080"
    assert urls.valid_name(urls.site_name("http://[::1]:8080/"))


def test_local():
    assert urls.is_local("http://127.0.0.1:8000/")
    assert urls.is_local("http://localhost:8000/")
    assert not urls.is_local("https://example.com/")
