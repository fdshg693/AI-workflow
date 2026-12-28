from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import replace

import pytest

from claude_docker import cli
from claude_docker.config import IMAGE, PLACES, ROOT
from claude_docker.runner import Result


@pytest.fixture(autouse=True)
def places(monkeypatch, tmp_path):
    clone = tmp_path / "clone"
    clone.mkdir()
    shutil.copy(ROOT / "config.example.toml", clone)
    monkeypatch.delenv("CLAUDE_DOCKER_CONFIG", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(cli, "PLACES", replace(PLACES, project=clone))


def run_args(tmp_path) -> list[str]:
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("直す", encoding="utf-8")
    output = tmp_path / "out"
    return ["--source", str(tmp_path), "--prompt-file", str(prompt), "--output-dir", str(output)]


def test_init_then_run(monkeypatch, tmp_path, capsys) -> None:
    assert cli.main(["init"]) == 0
    path = tmp_path / "xdg" / "claude-docker" / "config.toml"
    assert str(path) in capsys.readouterr().out
    calls = []

    def fake(source, **kwargs):
        calls.append((source, kwargs))
        return Result(0, "success", "s", "done", b"patch", "log")

    monkeypatch.setattr(cli, "run", fake)
    assert cli.main(run_args(tmp_path)) == 0
    assert calls[0][0] == tmp_path and calls[0][1]["alias"] == "sonnet"
    captured = capsys.readouterr()
    assert json.loads(captured.out)["subtype"] == "success"
    assert f"設定: {path}" in captured.err
    assert (tmp_path / "out" / "changes.patch").read_bytes() == b"patch"

    assert cli.main(["init"]) == 1
    assert "上書きしません" in capsys.readouterr().err


def test_run_without_config_creates_nothing(tmp_path, capsys) -> None:
    with pytest.raises(SystemExit) as excinfo:
        cli.main(run_args(tmp_path))
    assert excinfo.value.code == 1
    assert "claude-docker init" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


def test_build_uses_the_clone(monkeypatch) -> None:
    calls = []

    def fake(command):
        calls.append(command)
        return subprocess.CompletedProcess(command, 3)

    monkeypatch.setattr(cli.subprocess, "run", fake)
    assert cli.main(["build"]) == 3
    assert calls == [["docker", "build", "-t", IMAGE, str(ROOT)]]
    assert (ROOT / "Dockerfile").is_file()


def test_build_without_docker(monkeypatch, capsys) -> None:
    def missing(command):
        raise FileNotFoundError("docker")

    monkeypatch.setattr(cli.subprocess, "run", missing)
    assert cli.main(["build"]) == 1
    assert "docker" in capsys.readouterr().err
