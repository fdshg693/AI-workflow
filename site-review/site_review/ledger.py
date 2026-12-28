"""サイトごとの台帳（``<記録の場所>/<名前>/ledger.json``）。評価をまたいで、指摘と、見た画面と、目的を溜める。

- ``findings`` — 指摘。変わらない番号（K1、K2…）、画面の型、最後に見つかった評価、見つかった評価の一覧、
  ユーザーの判断を持つ
- ``looks`` — デザインを見た記録。どの評価で、どの型の、どのページを見て、新しい指摘が何件あったか
- ``goals`` — 歩いた目的

ユーザーの判断の正本は、評価ごとの ``feedback.json``。台帳を読むたびに写し直す。
同じ指摘かどうかは ``checker`` が決め、番号の実在は ``check.py`` が確かめる。
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

from site_review import feedback
from site_review.changes import same_screen
from site_review.design import squash
from site_review.material import Material
from site_review.store import Run, Site, StoreError, read_json, write_json
from site_review.summary import summarize

QUIET = 2  # 続けてこの回数、新しい指摘が無ければ、後回しにする
MAX_ASK = 12  # 1 回の評価で、残っているかを確かめる古い指摘の数
MAX_PAST_GOALS = 30
FACT = "事実"
SEVERITY = {"high": 0, "medium": 1, "low": 2}


def path_of(url: str) -> str:
    """公開版と手元の版を同じサイトとして溜められるよう、オリジンを除く。"""
    parts = urlsplit(url)
    return (parts.path or "/") + (f"?{parts.query}" if parts.query else "")


def types_in(summary: dict) -> dict[str, str]:
    """パス → 画面の型。"""
    return {path_of(url): group["label"] for group in summary["groups"] for url in group["urls"]}


# --- 読み書き ---


def file(site: Site) -> Path:
    return site.home / "ledger.json"


def empty() -> dict:
    return {"next": 1, "reviews": [], "findings": [], "looks": [], "goals": []}


def load(site: Site, log: Callable[[str], None] = print) -> dict:
    """台帳。無ければ、今までの評価から作る（保存は、次の評価が終わったとき）。"""
    if file(site).is_file():
        data = read_json(file(site))
        if data.keys() != empty().keys():
            raise StoreError(f"記録の形式が違います: {file(site)}")
    else:
        data = _build(site, log)
    return sync(site, data)


def save(site: Site, data: dict) -> None:
    write_json(file(site), data)


def sync(site: Site, data: dict) -> dict:
    """ユーザーの判断を写す。いくつかの評価で判断していれば、いちばん新しいもの。"""
    given: dict[str, dict] = {}
    for entry in data["findings"]:
        found = []
        for review, no in entry["history"]:
            if review not in given:
                given[review] = feedback.load(site.home / "reviews" / review)["verdicts"]
            if verdict := given[review].get(str(no)):
                found.append(verdict)
        entry["verdict"] = max(found, key=lambda v: v["at"], default=None)
    return data


def _build(site: Site, log: Callable[[str], None]) -> dict:
    data = empty()
    for home in sorted(p.parent for p in (site.home / "reviews").glob("*/report.html")):
        state = read_json(home / "review.json")
        if not state.get("run"):
            continue
        try:
            run = site.load_run(state["run"])
        except StoreError:
            log(f"巡回の記録が無いので、台帳に入れません: {home.name}")
            continue
        blocked = {
            number
            for number, walk in enumerate(state["walks"], 1)
            if any(step.get("kind") == "hidden" for step in walk["steps"])
        }
        shown = []
        for old in state["findings"]:
            # 前の版は、目的を 1 つだけ持っていた
            goals = old.get("goals") or ([old["goal"]] if old.get("goal") else [])
            if old["kind"] in ("移動", "説明") and blocked & set(goals):
                continue  # 見せない設定のせいで迷ったものかもしれない
            shown.append(old | {"goals": goals, "also": old.get("also") or [], "same_as": []})
        _record(data, state, run, types_in(summarize(run)), shown)
    if data["reviews"]:
        log(f"今までの評価 {len(data['reviews'])} 回から、台帳を作りました")
    return data


# --- 記録する ---


def _elsewhere(entries: list[dict], path: str, also: list[str], types: dict[str, str]) -> list[str]:
    """``path`` のほかに同じ問題がある画面。型ごとに 1 つ。

    種類をまたいでまとめた指摘で、前に見つかった画面を忘れると、そこに残っていても「直った」になる。
    """
    found = {types.get(path, path): path}
    for other in [*also, *(p for e in entries for p in (e["path"], *e["also"]))]:
        found.setdefault(types.get(other, other), other)
    return [other for other in found.values() if other != path]


def _merge(data: dict, entries: list[dict], types: dict[str, str]) -> dict:
    """同じ指摘と分かったものを、いちばん小さい番号にまとめる。文面は、最後に挙がったもの。"""
    entry = min(entries, key=lambda e: int(e["id"][1:]))
    newest = max(entries, key=lambda e: max(e["history"]))
    kept = {"id": entry["id"], "merged": entry["merged"], "history": entry["history"]}
    for other in entries:
        if other is not entry:
            kept["history"] += other["history"]
            kept["merged"] += [other["id"], *other["merged"]]
            data["findings"].remove(other)
    kept["also"] = _elsewhere(entries, newest["path"], newest["also"], types)
    entry |= newest | kept
    if any(e["status"] == "open" for e in entries):
        entry |= {"status": "open", "fixed": None}
    return entry


def _record(data: dict, state: dict, run: Run, types: dict[str, str], shown: list[dict]) -> set:
    """``shown`` の指摘を台帳に入れ、台帳の番号と変化を書き足す。触れた番号を返す。"""
    review, touched = state["id"], set()
    paths = {page["id"]: path_of(url) for url, page in run.pages.items() if page["id"]}
    for finding in shown:
        by_id = {entry["id"]: entry for entry in data["findings"]}
        old = [by_id[id_] for id_ in dict.fromkeys(finding["same_as"])]
        if old:
            change = "back" if all(e["status"] == "fixed" for e in old) else "again"
            entry = min(old, key=lambda e: int(e["id"][1:]))
        else:
            entry, change = {"id": f"K{data['next']}", "history": [], "merged": []}, "new"
            entry |= {"verdict": None, "path": paths[finding["page"]], "also": []}
            data["next"] += 1
            data["findings"].append(entry)
        # 1 つの指摘が前の 2 件以上に当てはまっても、その 2 件が同じ問題とは限らない。まとめず、文面も変えない。
        # 変えると、片方の番号に両方の問題が入り、片方を直しても「直った」にならない
        if len(old) < 2:
            path = paths[finding["page"]]
            entry |= {k: finding[k] for k in ("kind", "problem", "who", "fix", "severity")}
            entry |= {k: finding[k] for k in ("image", "top", "bottom")}
            entry["quotes"] = [
                {"path": paths[q["page"]], "text": q["text"]} for q in finding.get("quotes", [])
            ]
            entry |= {
                "path": path,
                "type": types.get(path, path),
                "also": _elsewhere([entry], path, [paths[i] for i in finding["also"]], types),
                "last": review,
            }
        for same in old or [entry]:
            same |= {"status": "open", "checked": review, "run": run.id, "fixed": None}
            same["history"].append([review, finding["no"]])
            touched.add(same["id"])
        finding |= {"ledger": entry["id"], "change": change, "verdict": entry["verdict"]}
        finding["with"] = [e["id"] for e in old if e is not entry]
        finding["times"] = times(entry)
    fresh = [f for f in shown if f["change"] == "new"]
    for id_ in state["design"]["pages"]:
        label = types.get(paths[id_], paths[id_])
        new = sum(
            label in {types.get(paths[p], paths[p]) for p in (f["page"], *f["also"])} for f in fresh
        )
        data["looks"].append(
            {"review": review, "run": run.id, "path": paths[id_], "type": label, "new": new}
        )
    for walk in state["walks"]:
        if walk["steps"]:
            success = [paths[id_] for id_ in walk["goal"]["success"] if id_ in paths]
            data["goals"].append(
                {"review": review, "goal": walk["goal"]["goal"], "paths": success}
                | {"outcome": walk["outcome"]}
            )
    data["reviews"].append(review)
    return touched


def times(entry: dict) -> int:
    return len({review for review, _ in entry["history"]})


class Ledger:
    """今回の巡回から見た台帳。``data`` は評価を始めたときの写しで、終わるまで変えない。"""

    def __init__(self, site: Site, data: dict, mat: Material, first: list[str] | None = None):
        self.site, self.data, self.mat = site, data, mat
        self.first = first or []  # 持ち主が、先に確かめたいと言った指摘
        self.types = types_in(mat.summary)
        self.ids = {path_of(url): id_ for url, id_ in mat.ids.items()}  # 見せてよい画面だけ
        self.runs: dict[str, Run | None] = {}

    def _shown(self, path: str) -> bool:
        return not self.mat.site.hides(path)

    def type_of(self, path: str, known: str | None = None) -> str:
        return self.types.get(path, known or path)

    def _types(self, entry: dict) -> set[str]:
        own = self.type_of(entry["path"], entry["type"])
        return {own, *(self.type_of(path) for path in entry["also"])}

    def _entries(self) -> list[dict]:
        """AI に見せてよい指摘。隠した画面のものは、前に見せていても、もう見せない。"""
        return [e for e in self.data["findings"] if all(map(self._shown, (e["path"], *e["also"])))]

    # --- 画面を選ぶ ---

    def _same(self, run_id: str, path: str, now: str) -> bool:
        """``run_id`` の巡回のときの ``path`` と、今の画面 ``now``（番号）が同じか。"""
        if run_id == self.mat.run.id:
            return True
        if run_id not in self.runs:
            try:
                self.runs[run_id] = self.site.load_run(run_id)
            except StoreError:
                self.runs[run_id] = None
        run = self.runs[run_id]
        pages = run.pages if run else {}
        old = next((p for url, p in pages.items() if path_of(url) == path), None)
        if not old or old["state"] != "ok":
            return False
        before = self.site.run_dir(run_id) / "pages" / old["id"]
        return same_screen(old, before, self.mat.page(now), self.mat.pages_dir / now)

    def looks(self, label: str) -> list[dict]:
        return [x for x in self.data["looks"] if self.type_of(x["path"], x["type"]) == label]

    def _quiet(self, looks: list[dict], id_: str) -> bool:
        """続けて新しい指摘が無く、画面も変わっていない。"""
        if len(looks) < QUIET or any(look["new"] for look in looks[-QUIET:]):
            return False
        last = looks[-1]
        return self._same(last["run"], last["path"], self.ids.get(last["path"], id_))

    def order(self, goals: list[dict]) -> list[str]:
        """デザインを見る順の、型ごとの代表。

        後回しにしない型、見た回数の少ない型、埋め込みでない型、入口に近い型の順。
        型の中では、見た回数の少ないページ、目的の画面、見つけた順。
        """
        success = {id_ for goal in goals for id_ in goal["success"]}
        ranked = []
        for order, group in enumerate(self.mat.summary["groups"]):
            shown = [self.mat.ids[url] for url in group["urls"] if url in self.mat.ids]
            if not shown:
                continue
            looks = self.looks(group["label"])
            seen = [look["path"] for look in looks]
            id_ = min(
                shown,
                key=lambda i: (seen.count(path_of(self.mat.urls[i])), i not in success),
            )
            embedded = self.mat.summary["pages"][self.mat.urls[id_]]["embedded"]
            ranked.append((self._quiet(looks, id_), len(looks), embedded, order, id_))
        return [id_ for *_, id_ in sorted(ranked)]

    def unseen(self, data: dict | None = None) -> int:
        """まだ一度もデザインを見ていない型の数。"""
        seen = {self.type_of(x["path"], x["type"]) for x in (data or self.data)["looks"]}
        return len({self.types[path] for path in self.ids} - seen)

    # --- 役割ごとに渡すもの ---

    def past_goals(self) -> list[str]:
        shown = [g["goal"] for g in self.data["goals"] if all(map(self._shown, g["paths"]))]
        return list(dict.fromkeys(reversed(shown)))[:MAX_PAST_GOALS]

    def judged(self, verdict: str) -> list[str]:
        """そのように判断された指摘の文。理由があれば添える。"""
        result = []
        for entry in self._entries():
            if entry["verdict"] and entry["verdict"]["verdict"] == verdict:
                reason = entry["verdict"]["reason"]
                result.append(entry["problem"] + (f"（持ち主の説明: {reason}）" if reason else ""))
        return result

    def _to_ask(self) -> list[str]:
        """残っているかを確かめる指摘。撮り直した画面のものだけ。

        持ち主が指定したもの、画面が変わったもの、長く確かめていないもの、重いものの順。
        """
        ranked = []
        for entry in self._entries():
            if entry["status"] != "open" or entry["kind"] == FACT or missed(entry):
                continue
            if entry["run"] == self.mat.run.id or not (id_ := self.ids.get(entry["path"])):
                continue
            same = self._same(entry["run"], entry["path"], id_)
            wanted = entry["id"] in self.first
            ranked.append(
                (not wanted, same, entry["checked"], SEVERITY[entry["severity"]], entry["id"])
            )
        return [id_ for *_, id_ in sorted(ranked)[:MAX_ASK]]

    def known(self, findings: list[dict]) -> list[dict]:
        """``checker`` に渡す、前からの指摘。どの画面にもある部品の問題も突き合わせるので、全部渡す。"""
        asked = self._to_ask()
        if not findings and not asked:
            return []
        result = []
        for entry in self._entries():
            if entry["kind"] == FACT:
                continue
            pages = [self.ids[p] for p in (entry["path"], *entry["also"]) if p in self.ids]
            result.append(
                {key: entry[key] for key in ("id", "kind", "severity", "problem", "image")}
                | {
                    "quotes": self._quotes(entry),
                    "types": sorted(self._types(entry)),
                    "pages": pages,
                    "ask": entry["id"] in asked,
                }
            )
        return result

    def _quotes(self, entry: dict) -> list[dict]:
        """前に食い違っていた文と、今もその画面にあるか。今回開いていない画面のものは除く。"""
        return [
            {"page": self.ids[q["path"]], "text": q["text"]}
            | {"now": squash(q["text"]) in squash(self.mat.page(self.ids[q["path"]])["text"])}
            for q in entry.get("quotes", [])
            if q["path"] in self.ids
        ]

    # --- 評価の結果を入れる ---

    def settle(self, state: dict, checked: dict, number: Callable[[list], list]) -> dict:
        """新しい台帳を返す。``state`` に、出す指摘と前回との差を書く。"""
        data = sync(self.site, copy.deepcopy(self.data))
        by_id = {entry["id"]: entry for entry in data["findings"]}
        answers = dict(checked["known"])
        facts = [e["id"] for e in data["findings"] if e["kind"] == FACT]
        for group in [*checked["duplicates"], facts]:  # 壊れたリンクは、いつも 1 件にまとめて挙がる
            # 持ち主が「外れ」としたものと、そうでないものは、まとめない
            for judged in (True, False):
                same = [by_id[id_] for id_ in group if missed(by_id[id_]) is judged]
                if len(same) < 2:
                    continue
                entry = _merge(data, same, self.types)
                given = [answers[e["id"]] for e in same if e["id"] in answers]
                by_id |= {e["id"]: entry for e in same}
                if given:
                    answers[entry["id"]] = given[0]
        review, run = state["id"], self.mat.run
        facts = [e for e in data["findings"] if e["kind"] == FACT]
        shown, muted = [], []
        for finding in checked["findings"]:
            same = [*finding["same_as"], *(e["id"] for e in facts if finding["fact"])]
            valid = [id_ for id_ in same if not missed(by_id[id_])]
            if same and not valid:
                muted.append(finding | {"ledger": same[0], "verdict": by_id[same[0]]["verdict"]})
            else:
                shown.append(finding | {"same_as": valid})
        shown = number(shown)
        first, before = not data["reviews"], self.unseen()
        touched = _record(data, state, run, self.types, shown)

        # 開いていないページが残る巡回では、壊れたリンクが直ったとは言えない
        if not any(f["fact"] for f in checked["findings"]) and not self.mat.summary["limited"]:
            reason = "巡回で、開けないリンクが見つからなかった"
            gone = {"state": "gone", "reason": reason}
            answers |= {entry["id"]: gone for entry in facts if entry["run"] != run.id}
        fixed, left = [], []
        for entry in data["findings"]:
            if entry["id"] in touched or entry["status"] != "open" or missed(entry):
                continue
            answer = answers.get(entry["id"], {"state": "unasked", "reason": ""})
            # まだあるのに今回は開いていない画面があれば、そこで直ったかは分からない
            closed = [p for p in entry["also"] if p in self.types and p not in self.ids]
            if answer["state"] == "gone" and entry["kind"] != FACT and closed:
                reason = f"今回は開いていない画面がある（{'、'.join(closed)}）。{answer['reason']}"
                answer = {"state": "unsure", "reason": reason}
            if answer["state"] in ("gone", "there"):
                entry |= {"checked": review, "run": run.id}
            if answer["state"] == "gone":
                entry |= {"status": "fixed"}
                entry["fixed"] = {"review": review, "reason": answer["reason"]}
            item = self._snapshot(entry) | {"how": answer["state"], "reason": answer["reason"]}
            if item["how"] == "unasked" and entry["path"] not in self.ids:
                item["how"] = "absent"
            (fixed if answer["state"] == "gone" else left).append(item)
        state["findings"] = shown
        state["diff"] = {
            "first": first,
            "fixed": fixed,
            "left": sorted(left, key=lambda e: SEVERITY[e["severity"]]),
            "muted": muted,
            "going": sum(e["status"] == "open" and not missed(e) for e in data["findings"])
            - sum(f["change"] != "again" for f in shown),
            "types": len({self.types[path] for path in self.ids}),
            "unseen_before": before,
            "unseen": self.unseen(data),
        }
        return data

    def _snapshot(self, entry: dict) -> dict:
        id_ = self.ids.get(entry["path"])
        # 番号は、最後に挙がったレポートのもの。そこを開けば画像がある
        review, no = max(entry["history"])
        return {k: entry[k] for k in ("id", "kind", "problem", "fix", "severity", "verdict")} | {
            "page": id_,
            "name": self.mat.name(id_) if id_ else entry["path"],
            "review": review,
            "no": no,
            "times": times(entry),
        }


def missed(entry: dict) -> bool:
    return bool(entry["verdict"]) and entry["verdict"]["verdict"] == "miss"


def locate(data: dict, id_: str) -> tuple[str, int] | None:
    """台帳の番号 → 最後に挙がった評価と、そこでの番号。まとめた番号でも引ける。"""
    for entry in data["findings"]:
        if id_ == entry["id"] or id_ in entry["merged"]:
            review, no = max(entry["history"])
            return review, no
    return None
