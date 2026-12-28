import subprocess
import sys

import pytest
from site_review import cli, paths


@pytest.fixture
def place(monkeypatch, tmp_path):
    """作業先（Git）・ホーム・clone を、別々の一時フォルダにする。"""
    monkeypatch.delenv("SITE_REVIEW_CONFIG")
    monkeypatch.delenv("SITE_REVIEW_DATA")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(paths, "PROJECT", tmp_path / "clone")
    work = tmp_path / "work"
    for directory in (tmp_path / "clone", work / "sub"):
        directory.mkdir(parents=True)
    (tmp_path / "clone" / "config.example.toml").write_text("# 見本\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(work)], check=True)
    monkeypatch.chdir(work / "sub")
    return tmp_path


def write(path, text="x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_config_order(place, monkeypatch):
    with pytest.raises(paths.PathError, match="site-review init"):
        paths.find_config()
    found = [
        write(place / "clone" / "config.toml"),
        write(place / "xdg" / "site-review" / "config.toml"),
        write(place / "work" / ".site-review" / "config.toml"),
    ]
    for path in reversed(found):
        assert paths.find_config() == path
        path.unlink()
    monkeypatch.setenv("SITE_REVIEW_CONFIG", str(place / "env.toml"))
    write(found[0])
    assert paths.find_config() == place / "env.toml"  # 無くても、ほかを探さない
    assert paths.find_config(place / "given.toml") == place / "given.toml"


def test_empty_variables_are_unset(place, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", "")
    monkeypatch.setenv("SITE_REVIEW_CONFIG", "")
    monkeypatch.setenv("SITE_REVIEW_DATA", "")
    assert paths.find_data() == paths.shared_data()
    path = write(paths.Path.home() / ".config" / "site-review" / "config.toml")
    assert paths.find_config() == path


def test_shared_data(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(sys, "platform", "win32")
    assert paths.shared_data() == tmp_path / "site-review"
    monkeypatch.setattr(sys, "platform", "linux")
    assert paths.shared_data() == paths.Path.home() / ".local" / "share" / "site-review"


@pytest.mark.parametrize("name", ["site.json", "site.toml"])
def test_records_in_the_clone_stay_in_use(place, monkeypatch, name):
    inside = place / "clone" / "data"
    inside.mkdir()
    assert paths.find_data() == paths.shared_data()  # 空のフォルダは使わない
    write(inside / "s" / name)
    assert paths.find_data() == inside
    monkeypatch.setenv("SITE_REVIEW_DATA", str(place / "env"))
    assert paths.find_data() == place / "env"
    assert paths.find_data(place / "given") == place / "given"


def test_init(place, capsys):
    clone = write(place / "clone" / "config.toml")
    assert cli.main(["init"]) == 0
    path = place / "xdg" / "site-review" / "config.toml"
    assert path.read_text(encoding="utf-8") == "# 見本\n"
    assert not (path.parent / ".gitignore").exists()
    assert f"優先されます: {clone}" in capsys.readouterr().out
    path.write_text("直した", encoding="utf-8")
    assert cli.main(["init"]) == 2
    assert path.read_text(encoding="utf-8") == "直した"


def test_init_project_is_not_committed(place, capsys):
    assert cli.main(["init", "--project"]) == 0
    assert (place / "work" / ".site-review" / "config.toml").is_file()
    status = ["git", "-C", str(place / "work"), "status", "--porcelain"]
    assert subprocess.run(status, capture_output=True, check=True).stdout == b""
    # 端末共通のものを作っても、この作業先では使われない
    capsys.readouterr()
    assert cli.main(["init"]) == 0
    assert "のほうが優先されます" in capsys.readouterr().out


def test_places_are_shown(place, capsys):
    assert cli.main(["list"]) == 0
    out = capsys.readouterr()
    assert out.out == ""
    assert f"記録の場所: {paths.shared_data()}" in out.err
    config = write(place / "clone" / "config.toml", "壊れた設定")
    assert cli.main(["run", "http://localhost/"]) == 2
    assert f"設定: {config}" in capsys.readouterr().err


def test_map_does_not_look_for_the_config(place, monkeypatch):
    class Reached(Exception):
        pass

    def browser(*_):
        raise Reached

    monkeypatch.setattr(cli, "_browser", browser)
    with pytest.raises(Reached):
        cli.main(["map", "http://localhost/"])
