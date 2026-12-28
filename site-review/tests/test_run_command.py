"""``playwright-cli`` の代わりのプログラムで、呼び出しと出力の受け取りだけを確かめる。"""

import subprocess
import sys
import time

import pytest
from site_review.browser import Browser, BrowserError

# 常駐プロセスを残して終わる。出力先は、常駐プロセスにも引き継がれる
LEAVES_CHILD = """
import subprocess, sys
subprocess.Popen([sys.executable, "-c", "import time; time.sleep(8)"], close_fds=False,
                 stdin=subprocess.DEVNULL, stdout=sys.stdout, stderr=sys.stderr)
print('{"text": "開いた"}')
"""


@pytest.fixture
def browser(monkeypatch, tmp_path):
    real = subprocess.Popen

    def start(source):
        def popen(command, **options):
            return real([sys.executable, "-X", "utf8", "-c", source], **options)

        monkeypatch.setattr("site_review.browser.shutil.which", lambda _: "playwright-cli")
        monkeypatch.setattr("site_review.browser.subprocess.Popen", popen)
        return Browser("s", tmp_path)

    return start


def test_a_process_left_behind_does_not_block(browser):
    started = time.monotonic()
    assert browser(LEAVES_CHILD)._run("open") == {"text": "開いた"}
    assert time.monotonic() - started < 6


def test_failures_are_reported(browser):
    with pytest.raises(BrowserError, match="壊れた"):
        browser("import sys; print('壊れた', file=sys.stderr)")._run("open")
    with pytest.raises(BrowserError, match="だめ"):
        browser("""print('{"isError": true, "error": "だめ"}')""")._run("open")


def test_timeout(browser, monkeypatch):
    monkeypatch.setattr("site_review.browser._kill_tree", lambda process: process.kill())
    with pytest.raises(BrowserError, match="終わりません"):
        browser("import time; time.sleep(30)")._run("open", timeout=1)
