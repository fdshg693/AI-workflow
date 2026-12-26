"""テストごとの結果を JSON に書く pytest プラグイン。

クローンの中や ``uv run --no-project`` の環境でも読めるよう、標準ライブラリと pytest だけを使う。

- ``AR_REPORT``: 結果の出力先
- ``AR_DESELECT``: 流さないテストの nodeid の一覧（JSON）。件数が多いので引数では渡さない
"""

import json
import os

_outcomes = {}
_RANK = {"passed": 0, "skipped": 1, "xfailed": 1, "failed": 2}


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
