"""テストごとの結果を JSON に書く pytest プラグイン。

クローンの中や ``uv run --no-project`` の環境でも読めるよう、標準ライブラリと pytest だけを使う。

- ``AR_REPORT``: 結果の出力先
- ``AR_DESELECT``: 流さないテストの nodeid の一覧（JSON）。件数が多いので引数では渡さない
- ``AR_OPENED``: 開いたファイルの一覧を置くフォルダ。テストが起動した別の pytest も、ここに足す
"""

import importlib.util
import json
import os
import sys

_outcomes = {}
_RANK = {"passed": 0, "skipped": 1, "xfailed": 1, "failed": 2}
_opened = set()
_opened_dir = os.environ.get("AR_OPENED")


def _note_open(event, args):
    if event != "open" or not isinstance(args[0], (str, bytes)):
        return
    path = os.path.abspath(os.fsdecode(args[0]))
    if path.endswith(".pyc"):
        try:
            path = importlib.util.source_from_cache(path)
        except ValueError:
            pass  # __pycache__ の外に置いたもの
    _opened.add(path)


if _opened_dir:
    sys.addaudithook(_note_open)


def _record(nodeid, outcome):
    if _RANK[outcome] >= _RANK.get(_outcomes.get(nodeid), -1):
        _outcomes[nodeid] = outcome


def pytest_collection_modifyitems(config, items):
    path = os.environ.get("AR_DESELECT")
    if path:
        with open(path, encoding="utf-8") as file:
            skip = set(json.load(file))
        items[:] = [item for item in items if item.nodeid not in skip]
    if config.option.collectonly:
        for item in items:
            _outcomes[item.nodeid] = "passed"


def pytest_collectreport(report):
    if report.failed:
        _record(f"collect:{report.nodeid}", "failed")


def pytest_runtest_logreport(report):
    outcome = report.outcome
    if hasattr(report, "wasxfail"):
        outcome = "xfailed"
    _record(report.nodeid, outcome)


def pytest_sessionfinish():
    path = os.environ.get("AR_REPORT")
    if path:
        with open(path, "w", encoding="utf-8") as file:
            json.dump(_outcomes, file)
    if _opened_dir:
        with open(os.path.join(_opened_dir, f"{os.getpid()}.json"), "w", encoding="utf-8") as file:
            json.dump(sorted(_opened), file)
