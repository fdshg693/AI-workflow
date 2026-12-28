from __future__ import annotations

from pathlib import Path

import pytest

from claude_docker import config
from claude_docker.paths import PathError, Places


@pytest.fixture
def places(monkeypatch, tmp_path) -> Places:
    """作業先・端末共通の設定・clone を、別々の一時フォルダにする。"""
    clone, work = tmp_path / "clone", tmp_path / "work"
    clone.mkdir()
    work.mkdir()
    (clone / "config.example.toml").write_text("# 見本\n", encoding="utf-8")
    monkeypatch.delenv("TOOL_CONFIG", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.chdir(work)
    return Places("tool", clone, "TOOL_CONFIG")


def write(path: Path, text: str = "x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_config_order(places, monkeypatch, tmp_path) -> None:
    write(tmp_path / "work" / "config.toml")
    write(tmp_path / "work" / ".tool" / "config.toml")
    with pytest.raises(PathError, match="tool init"):  # 作業先の設定は使わない
        places.find_config()
    clone = write(tmp_path / "clone" / "config.toml")
    assert places.find_config() == clone
    user = write(tmp_path / "xdg" / "tool" / "config.toml")
    assert places.find_config() == user
    monkeypatch.setenv("TOOL_CONFIG", "env.toml")
    assert places.find_config() == tmp_path / "work" / "env.toml"  # 無くても、ほかを探さない
    assert places.find_config(Path("given.toml")) == tmp_path / "work" / "given.toml"
    monkeypatch.setenv("TOOL_CONFIG", " ")
    assert places.find_config() == user


@pytest.mark.parametrize("base", ["", "relative"])
def test_unusable_xdg_falls_back_to_home(places, monkeypatch, tmp_path, base) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", base)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    assert places.user_dir == tmp_path / "home" / ".config" / "tool"


def test_init(places, monkeypatch, tmp_path) -> None:
    clone = write(tmp_path / "clone" / "config.toml")
    text = "\n".join(places.init())
    path = tmp_path / "xdg" / "tool" / "config.toml"
    assert path.read_text(encoding="utf-8") == "# 見本\n"
    assert f"優先されます: {clone}" in text
    assert not (path.parent / ".env").exists()

    write(path, "直した")
    with pytest.raises(PathError, match="上書きしません"):
        places.init()
    assert path.read_text(encoding="utf-8") == "直した"

    path.unlink()
    monkeypatch.setenv("TOOL_CONFIG", str(tmp_path / "env.toml"))
    assert "TOOL_CONFIG の設定のほうが優先" in places.init()[-1]


def test_api_key_order(places, monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(config, "PLACES", places)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    write(tmp_path / "work" / ".env", "ANTHROPIC_API_KEY=work\n")
    caller = tmp_path / "caller.env"
    with pytest.raises(ValueError) as excinfo:
        config.api_key([caller])
    for path in (caller, *places.env_candidates()):
        assert str(path) in str(excinfo.value)

    write(tmp_path / "clone" / ".env", "ANTHROPIC_API_KEY=clone\n")
    write(tmp_path / "xdg" / "tool" / ".env", "ANTHROPIC_API_KEY=\n")
    assert config.api_key([caller]) == "clone"  # 空の値は飛ばす
    write(tmp_path / "xdg" / "tool" / ".env", "ANTHROPIC_API_KEY=user\n")
    assert config.api_key([caller]) == "user"
    write(caller, "ANTHROPIC_API_KEY=caller\n")
    assert config.api_key([caller]) == "caller"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "process")
    assert config.api_key([caller]) == "process"
