import pytest
from site_review import cli, profiles
from site_review.browser import script
from site_review.store import Site


def run(tmp_path, *args):
    return cli.main([args[0], "--data", str(tmp_path / "data"), *args[1:]])


@pytest.fixture(autouse=True)
def no_browser(monkeypatch, tmp_path):
    monkeypatch.setenv("BROWSER_PROFILES_ROOT", str(tmp_path / "profiles"))

    def fail(*_):
        raise AssertionError("ブラウザを開こうとした")

    monkeypatch.setattr(cli, "_browser", fail)


@pytest.mark.parametrize(
    "args",
    [
        ("map", "ftp://e.com/"),
        ("map", "https://user:pw@e.com/"),
        ("map", "https://e.com/", "--name", "../x"),
        ("map", "https://e.com/", "--interval", "0"),
        ("map", "https://e.com/", "--scope", "docs"),
        ("map", "https://e.com/", "--profile", "missing"),
        ("map", "http://localhost/docs/", "--scope", "C:/Program Files/Git/docs/"),
        ("delete", "../x"),
        ("delete", "missing"),
    ],
)
def test_bad_input_stops_before_the_browser(tmp_path, args):
    assert run(tmp_path, *args) == 2


def test_git_bash_path_hint(tmp_path, capsys):
    run(tmp_path, "map", "http://localhost/docs/", "--scope", "C:/Program Files/Git/docs/")
    assert "--scope docs/" in capsys.readouterr().err


def test_delete_needs_yes(tmp_path):
    site = Site("s", tmp_path / "data")
    site.update(start="http://localhost/")
    assert run(tmp_path, "delete", "s") == 1
    assert site.home.exists()
    assert run(tmp_path, "delete", "s", "--yes") == 0
    assert not site.home.exists()


def test_profile_root(monkeypatch, tmp_path):
    assert profiles.root() == tmp_path / "profiles"
    monkeypatch.delenv("BROWSER_PROFILES_ROOT")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert profiles.root() == tmp_path / "claude-browser-profiles"


def test_urls_are_embedded_as_data():
    source = script("goto", {"url": 'http://e.com/?a=1&calc="%PATH%\u2028'})
    assert "__ARGS__" not in source
    assert r"\u2028" in source and r"\"%PATH%" in source


def test_version(capsys):
    with pytest.raises(SystemExit) as exit_:
        cli.main(["--version"])
    assert exit_.value.code == 0
    assert capsys.readouterr().out.startswith("site-review ")
