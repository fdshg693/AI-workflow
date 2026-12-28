"""URL の正規化と、たどってよいかの判定。"""

from __future__ import annotations

import ipaddress
import re
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit

TRACKING = re.compile(r"^(utm_\w+|gclid|fbclid|msclkid|yclid|_ga|_gl|mc_cid|mc_eid)$", re.I)
# 開くだけで状態が変わりうる URL。広めに取り、飛ばしたものは地図に出す。
DANGEROUS_URL = re.compile(
    r"log[-_]?out|sign[-_]?out|log[-_]?off|delete|destroy|unsubscribe|deactivate|revoke"
    r"|/oauth2/",
    re.I,
)
DANGEROUS_TEXT = re.compile(
    r"^\s*(ログアウト|サインアウト|削除|削除する|退会|退会する|log ?out|sign ?out|delete)\s*$", re.I
)
# .md や .json は HTML のページの URL にも使われるので、開いてから中身の種類で決める。
FILE_SUFFIX = re.compile(
    r"\.(zip|gz|tgz|tar|7z|rar|pdf|docx?|xlsx?|pptx?|csv|tsv"
    r"|png|jpe?g|gif|svg|webp|avif|ico|mp[34]|webm|mov|wav|exe|msi|dmg|apk|whl|css|m?js"
    r"|woff2?|ttf|otf)$",
    re.I,
)
AUTH_HOST = re.compile(
    r"^(accounts\.google\.com|login\.microsoftonline\.com|login\.live\.com|appleid\.apple\.com)$"
    r"|\.(okta|auth0|onelogin|amazoncognito)\.com$",
    re.I,
)
AUTH_PATH = re.compile(r"/(log[-_]?in|sign[-_]?in|sso|oauth2?)(/|\.\w+$|$)", re.I)

ID_SEGMENT = re.compile(
    r"^(\d+"
    r"|\d{4}-\d{2}(-\d{2})?"
    r"|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
    r"|(?=[a-f]*\d)[0-9a-f]{7,}"
    r"|(?=[^\W_]*\d)(?=[^\W_]*[A-Za-z])[0-9A-Za-z]{16,})$",
    re.I,
)


def normalize(url: str, base: str | None = None) -> str | None:
    """同じページを 1 つの URL にそろえる。http(s) でなければ None。"""
    try:
        parts = urlsplit(urljoin(base, url) if base else url)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    host = parts.hostname.lower()
    host = f"[{host}]" if ":" in host else host
    if port and port != {"http": 80, "https": 443}[parts.scheme]:
        host = f"{host}:{port}"
    path = re.sub(r"/index\.html?$", "/", parts.path or "/")
    query = "&".join(
        pair for pair in parts.query.split("&") if pair and not TRACKING.match(pair.split("=")[0])
    )
    return urlunsplit((parts.scheme, host, path, query, ""))


def origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def in_scope(url: str, start: str, scope: str) -> bool:
    if origin(url) != origin(start):
        return False
    path = urlsplit(url).path
    return path == scope.rstrip("/") or path.startswith(scope.rstrip("/") + "/")


def is_dangerous(url: str, text: str = "") -> bool:
    parts = urlsplit(url)
    return bool(
        DANGEROUS_URL.search(unquote(f"{parts.path}?{parts.query}")) or DANGEROUS_TEXT.match(text)
    )


def is_file(url: str) -> bool:
    return bool(FILE_SUFFIX.search(urlsplit(url).path))


def is_auth_wall(requested: str, final: str, has_password: bool, status: int | None) -> bool:
    """開こうとしたページの代わりに、認証の画面が出たか。"""
    if status == 401:
        return True
    if normalize(requested) == normalize(final):
        return False
    parts = urlsplit(final)
    return bool(
        has_password or AUTH_HOST.search(parts.hostname or "") or AUTH_PATH.search(parts.path)
    )


def is_local(url: str) -> bool:
    host = urlsplit(url).hostname or ""
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or address.is_private


def shape(url: str) -> str:
    """ID を 1 つにまとめたパスの形。クエリは名前だけを残す。"""
    parts = urlsplit(url)
    path = "/".join(":id" if ID_SEGMENT.match(s) else s for s in unquote(parts.path).split("/"))
    names = sorted({pair.split("=")[0] for pair in parts.query.split("&") if pair})
    return path + (f"?{'&'.join(names)}" if names else "")


def site_name(url: str) -> str:
    return re.sub(r"[^a-z0-9.-]+", "-", urlsplit(url).netloc.lower()).strip("-.")


NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,99}$", re.I)


def valid_name(name: str) -> bool:
    """フォルダ名・セッション名・プロファイル名に使える文字だけか。"""
    return bool(NAME.match(name)) and not name.endswith(".")
