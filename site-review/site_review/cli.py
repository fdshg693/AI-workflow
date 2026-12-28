"""``site-review`` コマンド。"""

from __future__ import annotations

import argparse
import re
import sys
import time
from importlib.metadata import version
from pathlib import Path
from urllib.parse import urlsplit

from site_review import export, feedback, ledger, paths, profiles, urls
from site_review.browser import Browser, BrowserError
from site_review.crawl import Crawler, default_settings
from site_review.mapview import write_map
from site_review.settings import (
    ConfigError,
    Settings,
    SiteSettings,
    load_settings,
    load_site_settings,
)
from site_review.store import DONE, Run, Site, StoreError, read_json, sites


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
            browser.prepare()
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
    config = paths.find_config(args.config)
    print(f"設定: {config}", file=sys.stderr)
    settings = load_settings(config)  # 設定の誤りは、巡回の前に知らせる
    site = _site(args, _url(args.url))
    site_settings = load_site_settings(site.home)
    if args.rounds < 1:
        raise UsageError("--rounds は 1 以上にしてください")
    if args.resume:
        if args.reuse or args.fresh or args.goal or args.check or args.rounds > 1:
            raise UsageError(
                "--resume は、止まった評価を始めたときの条件で続けます。"
                "--reuse・--fresh・--goal・--check・--rounds と一緒には使えません"
            )
        return _resume(site, settings, site_settings)
    first = _to_check(site, args.check)  # 番号の誤りは、巡回の前に知らせる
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
        return _review(site, run, settings, site_settings, rounds=args.rounds, first=first)


def _to_check(site: Site, ids: list[str]) -> list[str]:
    """先に確かめる指摘の番号。まとめた番号は、まとめた先の番号にする。"""
    if not ids:
        return []
    entries = export.pick(ledger.load(site), ids)
    if closed := [e["id"] for e in entries if e["status"] != "open" or ledger.missed(e)]:
        raise UsageError(f"直ったか「外れ」とした指摘なので、確かめません: {', '.join(closed)}")
    if len(entries) > ledger.MAX_ASK:
        raise UsageError(f"--check は {ledger.MAX_ASK} 件までにしてください")
    return [e["id"] for e in entries]


def _resume(site: Site, settings: Settings, site_settings: SiteSettings) -> int:
    from site_review.review import unfinished

    with site.lock():
        home = unfinished(site)
        run = site.load_run(read_json(home / "review.json")["run"])
        print(f"途中で止まった評価を続けます（{home.name}）")
        return _review(site, run, settings, site_settings, home=home)


def _review(
    site: Site,
    run: Run,
    settings: Settings,
    site_settings: SiteSettings,
    rounds: int = 1,
    home: Path | None = None,
    first: list[str] | None = None,
) -> int:
    from site_review.review import Review, next_round, one_round

    print(f"\n評価を始めます。費用の上限は ${settings.max_cost_usd} です", flush=True)
    now: dict | None = one_round() | {"of": rounds}
    while now:
        review = Review(site, run, settings, site_settings, home=home, round_=now, first=first)
        now, home = review.state["round"], None
        if now["of"] > 1:
            print(f"\n--- {now['no']} 回目（最大 {now['of']} 回） ---", flush=True)
        page = review.go()
        state = review.state
        _summary(state, page)
        now, why = next_round(state, settings)
        if why:
            print(why)
    if state["status"] == "done":
        return 0
    print(f"途中で止まりました: {state['reason']}", file=sys.stderr)
    return 0 if state["status"] == "limit" else 130 if state["status"] == "interrupted" else 1


def _summary(state: dict, page: Path) -> None:
    print(f"\n指摘: {len(state['findings'])} 件  費用: ${state['cost_usd']:.2f}")
    if (diff := state["diff"]) and not diff["first"]:
        new = sum(f["change"] == "new" for f in state["findings"])
        print(f"新しい {new} 件  続いている {diff['going']} 件  直った {len(diff['fixed'])} 件")
    if diff:
        print(f"デザインを見ていない画面の種類: {diff['unseen_before']} → {diff['unseen']}")
    print(f"レポート: {page}")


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


def cmd_init(args: argparse.Namespace) -> int:
    path, notes = paths.init_config(args.project)
    print(f"設定を作りました: {path}")
    for note in notes:
        print(note)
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


def _place(site: Site, home: Path, verdicts: list[str]) -> dict[Path, list[str]]:
    """評価のフォルダ → 判断。``K3=外れ`` は、その指摘が最後に挙がったレポートへの判断にする。"""
    placed: dict[Path, list[str]] = {home: []}
    data = None
    for text in verdicts:
        if not (match := re.match(r"\s*(K\d+)(\s*[=＝].*)", text, re.S | re.I)):
            placed[home].append(text)
            continue
        data = data or ledger.load(site)
        if not (found := ledger.locate(data, match[1].upper())):
            raise UsageError(f"台帳に無い番号です: {match[1]}")
        placed.setdefault(site.home / "reviews" / found[0], []).append(f"{found[1]}{match[2]}")
    return placed


def cmd_feedback(args: argparse.Namespace) -> int:
    site = _known(args)
    with site.lock():
        home = feedback.find(site, args.review)
        if args.verdicts or args.note:
            placed = _place(site, home, args.verdicts)
            for target, verdicts in placed.items():  # 全部を確かめてから書く
                feedback.check(target, verdicts, args.note)
            for target, verdicts in placed.items():
                feedback.add(target, verdicts, args.note if target == home else [])
            if ledger.file(site).is_file():
                ledger.save(site, ledger.load(site))
        print(f"評価: {home.name}")
        for line in feedback.lines(home):
            print(line)
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    site = _known(args)
    with site.lock():
        path, count = export.write(site, ledger.load(site), args.ids)
    print(f"{count} 件を書き出しました（{len(path.read_text(encoding='utf-8'))} 文字）: {path}")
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
    shared.add_argument(
        "--data",
        type=Path,
        help=f"記録を置くフォルダ（既定は環境変数 {paths.DATA_ENV}。無ければ、記録があるなら clone の中、ほかは端末共通の場所）",
    )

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
    review.add_argument(
        "--check",
        nargs="+",
        default=[],
        metavar="K番号",
        help="直ったかを先に確かめたい指摘。書かなければ、画面が変わったものから選ぶ",
    )
    review.add_argument("--reuse", action="store_true", help="巡回せず、前回の記録を評価する")
    review.add_argument(
        "--rounds",
        type=int,
        default=1,
        help="1 回の巡回を、この回数まで続けて評価する。費用と時間の上限は全体で 1 つ（既定 1）",
    )
    review.add_argument(
        "--resume", action="store_true", help="途中で止まった評価を続ける（済んだ分は課金しない）"
    )
    review.add_argument(
        "--config",
        type=Path,
        help=f"設定ファイル（既定は環境変数 {paths.CONFIG_ENV}、無ければ作業先、端末共通の順に探す）",
    )
    review.set_defaults(run=cmd_run)

    init = commands.add_parser("init", help="run に使う設定を、見本から作る")
    init.add_argument(
        "--project",
        action="store_true",
        help="端末共通の場所でなく、作業先の .site-review/ に作る（コミットされない）",
    )
    init.set_defaults(run=cmd_init)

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
        help='「3=当たり」「"5=外れ: 理由"」「K12=外れ」（K は台帳の番号）。判断は 当たり・外れ・好みの問題。無ければ一覧を出す',
    )
    judge.add_argument("--note", action="append", default=[], help="全体への感想（何度でも書ける）")
    judge.add_argument("--review", help="評価の ID（既定は最後のレポート）")
    judge.set_defaults(run=cmd_feedback)
    out = commands.add_parser(
        "export", parents=[shared], help="指摘を、直す AI に渡す Markdown に書き出す（課金なし）"
    )
    out.add_argument("site", help="記録の名前")
    out.add_argument("ids", nargs="*", metavar="K番号", help="無ければ、残っている指摘を全部")
    out.set_defaults(run=cmd_export)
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
        if "data" in args:
            args.data = paths.find_data(args.data)
            print(f"記録の場所: {args.data}", file=sys.stderr)
        return args.run(args)
    except (
        UsageError,
        StoreError,
        BrowserError,
        ConfigError,
        paths.PathError,
        feedback.FeedbackError,
    ) as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
