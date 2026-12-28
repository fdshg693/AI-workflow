"""config.toml loading, model selection, and how the entry points report configuration errors.

Uses neither the AI API, a browser, nor the developer's config.toml / .env.
"""

from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from scripts.server import app as server_app
from scripts.server import main as server_main
from scripts.server.session_manager import SessionManager
from scripts.vertical_slice import config
from scripts.vertical_slice import main as cli_main

APP_ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = APP_ROOT / "config.example.toml"
STORY = APP_ROOT / "scripts" / "stories" / "search-demo.yaml"

TWO_MODELS = """
[models]
default = "a"

[models.a]
provider = "one"
id = "model-a"

[models.b]
provider = "two"
id = "model-b"

[providers.one]
base_url = "https://one.example/v1"
api_key_env = "OPENAI_API_KEY"

[providers.two]
base_url = "https://two.example/v1"
api_key_env = "TEST_SECOND_KEY"
"""


@pytest.fixture(autouse=True)
def config_path(tmp_path, monkeypatch) -> Path:
    """An isolated environment. Returns where config.toml is expected; not created."""
    for name in ("AI_MODEL", "OPENAI_API_KEY", "OPENAI_BASE_URL", "TEST_SECOND_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(cli_main, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setattr(server_main, "load_dotenv", lambda *args, **kwargs: None)
    path = tmp_path / "config.toml"
    monkeypatch.setattr(config, "CONFIG_PATH", path)
    return path


@pytest.fixture
def keys(monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "key-one")
    monkeypatch.setenv("TEST_SECOND_KEY", "key-two")


def test_example_loads_and_defaults_to_terra(keys, caplog):
    caplog.set_level(logging.INFO)
    catalog = config.load_config(EXAMPLE)
    model = config.resolve_model(path=EXAMPLE)

    assert catalog.default == "terra"
    assert (model.id, model.base_url) == ("gpt-6.1-terra", "https://api.openai.com/v1")
    assert "model alias=terra id=gpt-6.1-terra provider=openai" in caplog.text
    assert "key-one" not in caplog.text
    assert "key-one" not in repr(model)


@pytest.mark.parametrize(
    ("requested", "env", "expected"),
    [
        (None, None, "model-a"),
        (None, "", "model-a"),
        (None, "b", "model-b"),
        ("a", "b", "model-a"),
        ("b", None, "model-b"),
    ],
)
def test_model_precedence(config_path, keys, monkeypatch, requested, env, expected):
    config_path.write_text(TWO_MODELS, encoding="utf-8")
    if env is not None:
        monkeypatch.setenv("AI_MODEL", env)

    assert config.resolve_model(requested).id == expected


@pytest.mark.parametrize("source", ["--model", "AI_MODEL"])
def test_model_id_is_not_an_alias(config_path, keys, monkeypatch, source):
    config_path.write_text(TWO_MODELS, encoding="utf-8")
    if source == "AI_MODEL":
        monkeypatch.setenv("AI_MODEL", "model-a")

    with pytest.raises(config.ConfigError) as error:
        config.resolve_model("model-a" if source == "--model" else None)

    assert f"{source}: unknown model alias 'model-a'" in str(error.value)
    assert "a, b" in str(error.value)


@pytest.mark.parametrize(
    ("old", "new", "key"),
    [
        ("[models]", "extra = 1\n[models]", "extra"),
        ('id = "model-a"', 'id = "model-a"\ntemperature = 1', "models.a.temperature"),
        ('default = "a"', 'default = "a"\nfallback = "b"', "models.fallback"),
        (
            'api_key_env = "TEST_SECOND_KEY"',
            'api_key_env = "X"\nregion = "x"',
            "providers.two.region",
        ),
        ('id = "model-a"', "id = 1", "models.a.id"),
        ('id = "model-a"', 'id = "model-a"\nnote = 1', "models.a.note"),
        ('id = "model-a"', 'id = " "', "models.a.id"),
        ('base_url = "https://one.example/v1"', "", "providers.one.base_url"),
        ('api_key_env = "TEST_SECOND_KEY"', "", "providers.two.api_key_env"),
        ('default = "a"', "", "models.default"),
        ('default = "a"', 'default = "missing"', "models.default"),
        ('provider = "one"', 'provider = "missing"', "models.a.provider"),
        ('id = "model-a"', 'id = "model-a"\napi_key = "x"', "models.a.api_key"),
        ('id = "model-a"', 'id = "model-a"\nauth_token = "x"', "models.a.auth_token"),
        ("[providers.one]", '[providers.one]\nclient_secret = "x"', "providers.one.client_secret"),
    ],
)
def test_invalid_config_names_file_and_key(config_path, old, new, key):
    assert old in TWO_MODELS
    config_path.write_text(TWO_MODELS.replace(old, new, 1), encoding="utf-8")

    with pytest.raises(config.ConfigError) as error:
        config.load_config()

    assert str(error.value).startswith(f"{config_path.resolve()}: {key}: ")


def test_broken_toml_names_file(config_path):
    config_path.write_text("[models", encoding="utf-8")

    with pytest.raises(config.ConfigError, match="cannot read"):
        config.load_config()


def test_missing_config_says_how_to_create_it(config_path):
    with pytest.raises(config.ConfigError) as error:
        config.load_config()

    assert str(config_path.resolve()) in str(error.value)
    assert "just env" in str(error.value)


def test_missing_api_key_is_separate_from_config_validation(config_path):
    config_path.write_text(TWO_MODELS, encoding="utf-8")
    config.load_config()

    with pytest.raises(config.ConfigError) as error:
        config.resolve_model("b")

    assert "TEST_SECOND_KEY" in str(error.value)
    assert str(config.ENV_PATH) in str(error.value)


@pytest.mark.parametrize(
    ("env_url", "warns"),
    [
        ("https://proxy.example/v1?token=hidden", True),
        ("https://one.example/v1", False),
        ("https://one.example/v1/", False),
        ("", False),
    ],
)
def test_openai_base_url_is_ignored(config_path, keys, monkeypatch, caplog, env_url, warns):
    config_path.write_text(TWO_MODELS, encoding="utf-8")
    monkeypatch.setenv("OPENAI_BASE_URL", env_url)

    model = config.resolve_model()

    assert model.base_url == "https://one.example/v1"
    assert ("OPENAI_BASE_URL is ignored" in caplog.text) is warns
    assert "hidden" not in caplog.text


@pytest.fixture
def sessions(monkeypatch) -> SessionManager:
    manager = SessionManager()
    monkeypatch.setattr(server_app, "sessions", manager)
    return manager


@pytest.fixture
def clients(monkeypatch) -> list:
    """Stubs the AI-driven part and records the (client, model) each request got."""
    seen: list = []

    def run(cli, client, model, *args, **kwargs):
        seen.append((client, model))
        return True, "x.spec.ts", [], "run"

    monkeypatch.setattr(server_app.orchestrator, "run_story", run)
    monkeypatch.setattr(server_app.orchestrator, "resume_story", run)
    return seen


def _resume(http: TestClient):
    body = {"tasks_log": "unused", "resume_before_step": 1, "story": str(STORY)}
    return http.post("/sessions/resume", json=body)


def test_config_error_leaves_no_session(sessions, clients):
    response = _resume(TestClient(server_app.app))

    assert response.status_code == 500
    assert "config.toml not found" in response.json()["detail"]
    assert sessions._sessions == {}
    assert clients == []


def test_run_reports_config_error(sessions, clients):
    sessions.create("s", story=str(STORY))

    response = TestClient(server_app.app).post("/sessions/s/run")

    assert response.status_code == 500
    assert "config.toml not found" in response.json()["detail"]
    assert clients == []


def test_config_changes_apply_to_the_next_request(
    config_path, keys, monkeypatch, sessions, clients
):
    monkeypatch.setenv("OPENAI_BASE_URL", "https://proxy.example/v1")
    sessions.create("s", story=str(STORY))
    http = TestClient(server_app.app)
    assert http.post("/sessions/s/run").status_code == 500

    config_path.write_text(TWO_MODELS, encoding="utf-8")
    assert http.post("/sessions/s/run").status_code == 200
    config_path.write_text(TWO_MODELS.replace('default = "a"', 'default = "b"'), encoding="utf-8")
    assert _resume(http).status_code == 201

    assert [(str(c.base_url), c.api_key, model) for c, model in clients] == [
        ("https://one.example/v1/", "key-one", "model-a"),
        ("https://two.example/v1/", "key-two", "model-b"),
    ]
    assert all(client.is_closed() for client, _ in clients)


@pytest.mark.parametrize(
    ("content", "extra_args", "message"),
    [
        (None, [], "just env"),
        (TWO_MODELS, ["--model", "model-a"], "unknown model alias 'model-a'"),
    ],
)
def test_cli_stops_before_the_browser(config_path, keys, monkeypatch, content, extra_args, message):
    if content:
        config_path.write_text(content, encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["main", "--story", str(STORY), *extra_args])
    monkeypatch.setattr(cli_main, "CliExecutor", lambda **kwargs: pytest.fail("browser started"))

    with pytest.raises(SystemExit) as stopped:
        cli_main.main()

    assert str(stopped.value.code).startswith("error: ")
    assert message in str(stopped.value.code)


@pytest.mark.parametrize(
    ("extra_args", "runner"),
    [
        ([], "run_vertical_slice"),
        (
            ["--resume-tasks-log", "unused", "--resume-before-step", "1"],
            "resume_vertical_slice",
        ),
    ],
)
def test_cli_passes_the_selected_model_to_the_runner(
    config_path, keys, monkeypatch, extra_args, runner
):
    config_path.write_text(TWO_MODELS, encoding="utf-8")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://proxy.example/v1")
    monkeypatch.setattr("sys.argv", ["main", "--story", str(STORY), "--model", "b", *extra_args])
    monkeypatch.setattr(
        cli_main, "CliExecutor", lambda **kwargs: SimpleNamespace(close=lambda: None)
    )
    seen: list = []

    def stub(name):
        def run(story, cli, client, model, *args):
            seen.append((name, client, model))
            return True, "run"

        return run

    for name in ("run_vertical_slice", "resume_vertical_slice"):
        monkeypatch.setattr(cli_main, name, stub(name))

    with pytest.raises(SystemExit) as stopped:
        cli_main.main()

    assert stopped.value.code == 0
    [(called, client, model)] = seen
    assert (called, str(client.base_url), client.api_key, model) == (
        runner,
        "https://two.example/v1/",
        "key-two",
        "model-b",
    )
    assert client.is_closed()


@pytest.mark.parametrize(("content", "starts"), [(None, True), (TWO_MODELS, True), ("[", False)])
def test_server_startup_checks_config(config_path, monkeypatch, caplog, content, starts):
    if content:
        config_path.write_text(content, encoding="utf-8")
    started: list = []
    monkeypatch.setattr("sys.argv", ["main"])
    monkeypatch.setattr(server_main.uvicorn, "run", lambda *args, **kwargs: started.append(args))

    if starts:
        server_main.main()
    else:
        with pytest.raises(SystemExit, match="error: "):
            server_main.main()

    assert bool(started) is starts
    assert ("not found" in caplog.text) is (content is None)
