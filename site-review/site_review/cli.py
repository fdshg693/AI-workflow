"""``site-review`` コマンド。"""

from __future__ import annotations

import argparse
import re
import sys
import time
from importlib.metadata import version
from pathlib import Path
from urllib.parse import urlsplit

from site_review import feedback, profiles, urls
from site_review.browser import Browser, BrowserError
from site_review.crawl import Crawler, default_settings
from site_review.mapview import write_map
from site_review.settings import (
    DEFAULT_CONFIG,
    ConfigError,
    Settings,
    SiteSettings,
    load_settings,
    load_site_settings,
)
from site_review.store import DATA, DONE, Run, Site, StoreError, sites


class UsageError(RuntimeError):
    pass


def _site(args: argparse.Namespace, url: str) -> Site:
    name = args.name or urls.site_name(url)
    if not urls.valid_name(name):
        raise UsageError(f"名前に使えるのは英数字と . _ - だけです: {name}")
    return Site(name, args.data)


def _url(text: str) -> str:
    url = urls.normalize(text)
    if not url:
        raise UsageError(f"http:// か https:// で始まる URL を渡してください: {text}")
    if urlsplit(text).username:
        raise UsageError("URL に資格情報を含めないでください")
    return url


def _profile(args: argparse.Namespace, site: Site) -> str | None:
    if getattr(args, "no_profile", False):
        return None
    name = args.profile or site.record().get("profile")
    if name:
        if not urls.valid_name(name):
            raise UsageError(f"プロファイル名に使えない文字があります: {name}")
        if not profiles.exists(name) and args.command in ("map", "run"):
            raise UsageError(
                f"プロファイルがありません: {profiles.path(name)}\n"
                "先に site-review login でログインしてください"
            )
        return name
    if args.command == "login" or profiles.exists(site.name):
        return site.name
    return None


def _browser(site: Site, profile: str | None) -> Browser:
    return Browser(
        f"site-review-{site.name}", site.home, profiles.path(profile) if profile else None
    )


def _crawl(args: argparse.Namespace) -> tuple[Site, Run, int]:
    """巡回して地図を作る。最後の値は終了コード。"""
    start = _url(args.url)
    site = _site(args, start)
    if re.match(r"[A-Za-z]:[\\/]", args.scope or ""):
        raise UsageError(
            f"--scope が Windows のパスに書き換えられています: {args.scope}\n"
            "Git Bash では、先頭の / を付けずに書いてください（例: --scope docs/）"
        )
    scope = "/" + (args.scope or "/").strip("/")
    if not urls.in_scope(start, start, scope):
        raise UsageError(f"入口の URL が --scope {scope} の外にあります: {start}")
    settings = default_settings(start)
    for key in ("max_pages", "per_type", "interval", "settle"):
        if (value := getattr(args, key)) is not None:
            settings[key] = value
    if settings["max_pages"] < 1 or settings["per_type"] < 1 or settings["settle"] < 0:
        raise UsageError("--max-pages と --per-type は 1 以上、--settle は 0 以上にしてください")
    if not urls.is_local(start) and settings["interval"] < 1:
        raise UsageError("外部のサイトでは、--interval は 1 秒以上にしてください")

    with site.lock():
        profile = _profile(args, site)
        last = site.latest()
        if last and last.status != DONE and (last.start, last.scope) == (start, scope):
            resume = not args.fresh
        else:
            resume = False
        run = last if resume and last else site.new_run(start, scope, settings)
        if resume:
            run.settings = settings
            print(f"前回の続きから進めます（{run.id}、開いたページ {run.opened}）")
        if profile:
            print(f"ログイン済みのプロファイルを使います: {profile}")
            site.update(profile=profile)
        browser = _browser(site, profile)
        browser.open()
        try:
            browser.silence_dialogs()
            Crawler(site, run, browser, logged_in=bool(profile)).crawl()
        finally:
            browser.close()
        page = write_map(site, run)
    ok = sum(p["state"] == "ok" for p in run.pages.values())
    print(f"\n開いたページ: {ok}  見つけた URL: {len(run.candidates)}\n地図: {page}")
    if run.status == DONE:
        return site, run, 0
    print(f"途中で止まりました: {run.reason}", file=sys.stderr)
    if run.status == "auth":
        print(
            f"次でログインしたあと、同じコマンドをもう一度実行すると続きから進みます:\n"
            f'  site-review login "{start}" --name {site.name}',
            file=sys.stderr,
        )
        return site, run, 3
    return site, run, 1


def cmd_map(args: argparse.Namespace) -> int:
    return _crawl(args)[2]


def _last_crawl(args: argparse.Namespace) -> tuple[Site, Run]:
    site = _site(args, _url(args.url))
    run = site.latest()
    if not run or run.status != DONE:
        raise UsageError(f"最後まで終わった巡回がありません: {site.home}\n--reuse を外してください")
    if run.start != _url(args.url):
        raise UsageError(f"最後の巡回は、別の入口から始めたものです: {run.start}")
    return site, run


def cmd_run(args: argparse.Namespace) -> int:
    settings = load_settings(args.config)  # 設定の誤りは、巡回の前に知らせる
    site = _site(args, _url(args.url))
    site_settings = load_site_settings(site.home)
    if args.goal:
        site_settings = SiteSettings((*args.goal, *site_settings.goals), site_settings.hide)
    if args.reuse:
        site, run = _last_crawl(args)
        print(f"前回の巡回を使います（{run.id}）")
    else:
        site, run, code = _crawl(args)
        if code:
            print("巡回が終わっていないので、評価は始めません（課金はありません）", file=sys.stderr)
            return code
    with site.lock():
        return _review(site, run, settings, site_settings)


def _review(site: Site, run: Run, settings: Settings, site_settings: SiteSettings) -> int:
    from site_review.review import Review

    print(f"\n評価を始めます。費用の上限は ${settings.max_cost_usd} です", flush=True)
    review = Review(site, run, settings, site_settings)
    page = review.go()
    state = review.state
    print(f"\n指摘: {len(state['findings'])} 件  費用: ${state['cost_usd']:.2f}\nレポート: {page}")
    if state["status"] == "done":
        return 0
    print(f"途中で止まりました: {state['reason']}", file=sys.stderr)
    return 0 if state["status"] == "limit" else 130 if state["status"] == "interrupted" else 1


def cmd_login(args: argparse.Namespace) -> int:
    start = _url(args.url)
    site = _site(args, start)
    with site.lock():
        profile = _profile(args, site)
        assert profile
        browser = _browser(site, profile)
        browser.open(headed=True)
        try:
            browser.goto(start)
            # ここからユーザーが終えるまで、ページに触れるコマンドを打たない。
            # 打つと、入力中の画面が記録に残りうる。`list` は画面を見ない。
            print(
                "開いた窓でログインしてください。パスワードなどを、このターミナルに入れないでください。"
            )
            print(
                "終わったら Enter を押してください（入力できない端末では、窓を閉じてください）。",
                flush=True,
            )
            # Windows では、入力が無くても isatty() が真になることがある。読んでみて決める
            if not sys.stdin.readline():
                deadline = time.monotonic() + args.timeout
                while browser.is_open():
                    if time.monotonic() > deadline:
                        raise BrowserError("ログインを待つ時間を過ぎました")
                    time.sleep(3)
        finally:
            browser.close()
        site.update(profile=profile, start=start)
    print(f"ログインを残しました: {profile}\n次は site-review map か run を実行してください")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    for site in sites(args.data):
        record = site.record()
        print(f"{site.name}\t{record.get('start', '')}\t{len(record['pages'])} ページ\t{site.home}")
    return 0


def _known(args: argparse.Namespace) -> Site:
    """名前で指した、記録のあるサイト。"""
    if not urls.valid_name(args.site):
        raise UsageError(f"サイト名が違います: {args.site}")
    site = Site(args.site, args.data)
    if not (site.home / "site.json").is_file():
        raise UsageError(f"記録がありません: {site.home}")
    return site


def cmd_feedback(args: argparse.Namespace) -> int:
    site = _known(args)
    with site.lock():
        home = feedback.find(site, args.review)
        if args.verdicts or args.note:
            feedback.add(home, args.verdicts, args.note)
        print(f"評価: {home.name}")
        for line in feedback.lines(home):
            print(line)
    return 0


def cmd_delete(args: argparse.Namespace) -> int:
    site = _known(args)
    size = sum(p.stat().st_size for p in site.home.rglob("*") if p.is_file())
    runs = len(list((site.home / "runs").glob("*")))
    print(f"{site.home}（実行 {runs} 回、{size / 1e6:.1f} MB）")
    if not args.yes:
        print("消すには --yes を付けてください。ログインのプロファイルは消えません")
        return 1
    site.delete()
    print("消しました")
    return 0


def parser() -> argparse.ArgumentParser:
    main = argparse.ArgumentParser(
        prog="site-review", description="サイトの地図を作り、移動とデザインを評価する"
    )
    main.add_argument(
        "--version", action="version", version=f"site-review {version('site-review')}"
    )
    commands = main.add_subparsers(dest="command", required=True)
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--data", type=Path, default=DATA, help=argparse.SUPPRESS)

    target = argparse.ArgumentParser(add_help=False, parents=[shared])
    target.add_argument("url", help="入口の URL")
    target.add_argument("--name", help="記録の名前（既定はホスト名とポート）")
    target.add_argument("--profile", help="ブラウザのプロファイル名（既定は記録の名前）")

    crawl = argparse.ArgumentParser(add_help=False, parents=[target])
    crawl.add_argument("--scope", help="このパスの下だけを見る（例: /docs/）")
    crawl.add_argument("--no-profile", action="store_true", help="ログインを使わずに開く")
    crawl.add_argument("--fresh", action="store_true", help="前回の続きにせず、最初から巡回する")
    crawl.add_argument("--max-pages", type=int, help="開く上限（既定: 手元 100、外部 20）")
    crawl.add_argument("--per-type", type=int, help="似たページを開く数（既定 3）")
    crawl.add_argument("--interval", type=float, help="間隔の秒数（既定: 手元 0、外部 1）")
    crawl.add_argument("--settle", type=float, help="表示が落ち着いたとみなす秒数（既定 2）")
    commands.add_parser(
        "map", parents=[crawl], help="巡回して地図の HTML を作る（課金なし）"
    ).set_defaults(run=cmd_map)

    review = commands.add_parser(
        "run", parents=[crawl], help="巡回し、移動とデザインを評価してレポートを作る（課金あり）"
    )
    review.add_argument("--goal", action="append", help="確かめたい訪問者の目的（何度でも書ける）")
    review.add_argument("--reuse", action="store_true", help="巡回せず、前回の記録を評価する")
    review.add_argument("--config", type=Path, default=DEFAULT_CONFIG, help="設定ファイル")
    review.set_defaults(run=cmd_run)

    login = commands.add_parser("login", parents=[target], help="窓を開き、ログインを残す")
    login.add_argument("--timeout", type=float, default=900, help="窓が閉じるのを待つ秒数")
    login.set_defaults(run=cmd_login)

    commands.add_parser("list", parents=[shared], help="記録の一覧").set_defaults(run=cmd_list)
    judge = commands.add_parser(
        "feedback", parents=[shared], help="レポートの指摘に、当たり・外れなどの判断を残す"
    )
    judge.add_argument("site", help="記録の名前")
    judge.add_argument(
        "verdicts",
        nargs="*",
        metavar="番号=判断",
        help='「3=当たり」「"5=外れ: 理由"」。判断は 当たり・外れ・好みの問題。無ければ一覧を出す',
    )
    judge.add_argument("--note", action="append", default=[], help="全体への感想（何度でも書ける）")
    judge.add_argument("--review", help="評価の ID（既定は最後のレポート）")
    judge.set_defaults(run=cmd_feedback)
    delete = commands.add_parser("delete", parents=[shared], help="サイトの記録を消す")
    delete.add_argument("site")
    delete.add_argument("--yes", action="store_true")
    delete.set_defaults(run=cmd_delete)
    return main


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    args = parser().parse_args(argv)
    try:
        return args.run(args)
    except (UsageError, StoreError, BrowserError, ConfigError, feedback.FeedbackError) as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
