"""agentflow/config.toml の読み込みと検証。

共通部分（カタログ・ワークフロー・コンポーネント・timeout_seconds・[git]）はここで検証する。
コア固有の部分（`[cores.<name>]`・`[providers.<p>]`・`limits.<core>`・`options.<core>`）は、
登録表から引いたコアの parse_* に渡して検証させる。秘密キーの検出はそれより先に設定全体へかける。
設定キーの意味は agentflow/config.example.toml のコメントが正。
"""

from __future__ import annotations

import dataclasses
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agentflow.common.git_step import DEFAULT_COMMIT_BRANCH_PREFIXES
from agentflow.common.interface import Core
from agentflow.common.paths import resolve_config_path
from agentflow.common.registry import Registry, default_registry
from agentflow.common.validate import Checker
from agentflow.common.workflow_registry import WorkflowSpec as WorkflowSpec
from agentflow.common.workflow_registry import discover, load_entry


@dataclass(frozen=True)
class ModelInfo:
    alias: str
    core: str
    id: str
    note: str
    provider: str | None = None
    role: str = ""


@dataclass(frozen=True)
class ModelCatalog:
    models: tuple[ModelInfo, ...]
    default_id: str

    def ids(self) -> tuple[str, ...]:
        return tuple(m.alias for m in self.models)

    def allowed(self) -> frozenset[str]:
        return frozenset(self.ids())

    def is_allowed(self, alias: str) -> bool:
        return alias in self.allowed()

    def get(self, alias: str) -> ModelInfo | None:
        return next((m for m in self.models if m.alias == alias), None)

    def allowed_text(self) -> str:
        return ", ".join(self.ids())

    def subset(self, aliases: tuple[str, ...]) -> ModelCatalog:
        """aliases の順に絞ったカタログ。default_id はそのまま持つ（候補外なら [default] の印が付かないだけ）。"""
        return ModelCatalog(tuple(m for a in aliases if (m := self.get(a))), self.default_id)

    def prompt_block(self) -> str:
        lines = ["利用可能なモデル（カタログのエイリアスだけを task.model に書く）:"]
        for m in self.models:
            mark = " [default]" if m.alias == self.default_id else ""
            role = f" role={m.role}" if m.role else ""
            lines.append(f"- `{m.alias}`{mark}{role} — {m.note}")
        return "\n".join(lines)


@dataclass(frozen=True)
class ComponentConfig:
    name: str
    model: str | None  # 省略時は models.default
    timeout_seconds: float
    limits: dict[str, Any]  # コア名 → そのコアの parse_limits の戻り値
    options: dict[str, Any]  # コア名 → そのコアの parse_options の戻り値
    cores: frozenset[str]  # このコンポーネントが使いうるコア


@dataclass(frozen=True)
class WorkflowConfig:
    name: str
    allowed: tuple[str, ...]  # planner に見せる候補・タスクの model に許すエイリアス
    settings: dict[str, int]
    components: dict[str, ComponentConfig]


@dataclass(frozen=True)
class Resolved:
    """1 回の実行に使うモデル・コア・上限。common.run.run_agent に渡す。"""

    workflow: str
    component: str
    model: ModelInfo
    core: Core
    timeout_seconds: float
    limits: Any
    options: Any
    core_config: Any
    provider: Any

    @property
    def alias(self) -> str:
        return self.model.alias

    def with_limit(self, core: str, key: str, value: Any) -> Resolved:
        """実行するコアが core のときだけ、limits の key を value に差し替えた写しを返す（CLI の上書き用）。
        limits はコアの parse_limits の戻り値で、dict か dataclass を想定する。
        """
        if self.model.core != core:
            return self
        if isinstance(self.limits, dict):
            limits = {**self.limits, key: value}
        elif dataclasses.is_dataclass(self.limits):
            limits = dataclasses.replace(self.limits, **{key: value})
        else:
            raise TypeError(f"limits の型 {type(self.limits).__name__} は上書きできません")
        return dataclasses.replace(self, limits=limits)


@dataclass(frozen=True)
class Config:
    path: Path
    catalog: ModelCatalog
    workflows: dict[str, WorkflowConfig]
    core_configs: dict[str, Any] = field(repr=False)
    providers: dict[str, dict[str, Any]] = field(
        repr=False
    )  # プロバイダ名 → コア名 → parse_provider の戻り値
    cores: dict[str, Core] = field(repr=False)
    # `--commit` を許すブランチ名の接頭辞（[git] commit_branch_prefixes）
    commit_branch_prefixes: tuple[str, ...] = DEFAULT_COMMIT_BRANCH_PREFIXES

    def workflow(self, name: str) -> WorkflowConfig:
        """[workflows.<name>] が無ければ ValueError（設定のパス付き）。起動時は load_config_or_exit が先に検査する。"""
        try:
            return self.workflows[name]
        except KeyError:
            raise ValueError(f"{self.path}: [workflows.{name}] がありません") from None

    def allowed_catalog(self, workflow: str) -> ModelCatalog:
        """planner への提示（prompt_block）とタスクの model の検証に使う、allowed_models で絞ったカタログ。"""
        return self.catalog.subset(self.workflow(workflow).allowed)

    def resolve_component(
        self,
        workflow: str,
        component: str,
        task_model: str | None = None,
        cli_model: str | None = None,
    ) -> Resolved:
        """モデルの優先順: タスクの model → CLI の --model → components.<c>.model → models.default。"""
        wf = self.workflow(workflow)
        comp = wf.components[component]
        key = f"workflows.{workflow}.components.{component}"
        if task_model:
            if task_model not in wf.allowed:
                raise ValueError(
                    f"{key}: タスクの model {task_model!r} は allowed_models にありません（許可: {', '.join(wf.allowed)}）"
                )
            alias = task_model
        elif cli_model:
            if not self.catalog.is_allowed(cli_model):
                raise ValueError(
                    f"--model {cli_model!r} はカタログにありません（許可: {self.catalog.allowed_text()}）"
                )
            alias = cli_model
        else:
            alias = comp.model or self.catalog.default_id
        model = self.catalog.get(alias)
        assert model is not None
        if model.core not in comp.limits:
            raise ValueError(
                f"{self.path}: {key}.limits.{model.core}: モデル {alias!r}（コア {model.core}）を使うには上限が必要です"
            )
        return Resolved(
            workflow=workflow,
            component=component,
            model=model,
            core=self.cores[model.core],
            timeout_seconds=comp.timeout_seconds,
            limits=comp.limits[model.core],
            options=comp.options.get(model.core),
            core_config=self.core_configs[model.core],
            provider=self.providers[model.provider][model.core] if model.provider else None,
        )


def load_config(
    path: Path | None = None,
    *,
    registry: Registry | None = None,
    workflows: dict[str, WorkflowSpec] | None = None,
) -> Config:
    """path を省くと common/paths.py の resolve_config_path() で探す。

    workflows を省くと、インストール済みのワークフローのうち設定に書かれたものの宣言から spec を引く。
    """
    path = Path(path).resolve() if path is not None else resolve_config_path()
    if not path.is_file():
        raise FileNotFoundError(
            f"設定がありません: {path}。config.example.toml をコピーして作ってください"
        )
    try:
        with path.open("rb") as f:
            data = tomllib.load(f)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"{path}: TOML: {exc}") from exc
    registry = registry or default_registry()
    c = Checker(path)
    c.no_secrets(data)
    c.table(data, "config", {"models", "cores", "providers", "workflows", "git"})

    # --- コア ---
    cores: dict[str, Core] = {}

    def core(name: str, key: str) -> Core:
        if name not in cores:
            if not registry.has(name):
                c.fail(
                    key,
                    f"未登録のコアです: {name!r}（登録済み: {', '.join(registry.names()) or 'なし'}）",
                )
            cores[name] = registry.get(name)
        return cores[name]

    # --- カタログ ---
    raw_models = c.table(data.get("models"), "models")
    default = c.string(raw_models.get("default"), "models.default")
    raw_providers = c.table(data.get("providers", {}), "providers")
    models: list[ModelInfo] = []
    seen: set[tuple[str, str]] = set()
    for alias, value in raw_models.items():
        if alias == "default":
            continue
        c.string(alias, "models")
        key = f"models.{alias}"
        value = c.table(value, key, {"core", "id", "provider", "note", "role"})
        core_name = c.string(value.get("core"), f"{key}.core")
        core(core_name, f"{key}.core")
        mid = c.string(value.get("id"), f"{key}.id")
        if (core_name, mid) in seen:
            c.fail(f"{key}.id", f"同じコア（{core_name}）でモデル ID が重複しています")
        seen.add((core_name, mid))
        provider = c.optional_string(value.get("provider"), f"{key}.provider") or None
        if provider is not None and provider not in raw_providers:
            c.fail(f"{key}.provider", "存在しないプロバイダです")
        if provider is None and cores[core_name].requires_provider:
            c.fail(
                f"{key}.provider",
                f"コア {core_name} のモデルには provider が必要です（[providers.<p>] を付けてください）",
            )
        note = c.string(value.get("note"), f"{key}.note")
        role = c.optional_string(value.get("role"), f"{key}.role")
        models.append(ModelInfo(alias, core_name, mid, note, provider, role))
    if not models:
        c.fail("models", "少なくとも 1 件必要です")
    catalog = ModelCatalog(tuple(models), default)
    if not catalog.is_allowed(default):
        c.fail("models.default", "存在しないエイリアスです")

    # --- [cores.<name>] ---
    raw_cores = c.table(data.get("cores", {}), "cores")
    core_configs: dict[str, Any] = {}
    for name in raw_cores:
        core(name, f"cores.{name}")
    for name in sorted(cores):
        key = f"cores.{name}"
        core_configs[name] = cores[name].parse_config(c.table(raw_cores.get(name, {}), key), c, key)

    # --- [providers.<p>]: 参照しているエイリアスのコアが検証する ---
    providers: dict[str, dict[str, Any]] = {}
    for pname, pvalue in raw_providers.items():
        key = f"providers.{pname}"
        c.table(pvalue, key)
        users = sorted({m.core for m in models if m.provider == pname})
        if not users:
            c.fail(
                key, "どのモデルからも参照されていません（キーを検証できないため削除してください）"
            )
        providers[pname] = {name: cores[name].parse_provider(pvalue, c, key) for name in users}

    # --- [workflows.<name>] ---
    # 書かれたテーブルだけ検証する。無いワークフローは起動時（Config.workflow）にエラーになる
    raw_workflows = c.table(data.get("workflows", {}), "workflows")
    specs = _installed_specs(c, raw_workflows) if workflows is None else workflows
    c.table(raw_workflows, "workflows", set(specs))
    result: dict[str, WorkflowConfig] = {}
    for wname, spec in specs.items():
        if wname not in raw_workflows:
            continue
        wkey = f"workflows.{wname}"
        raw = c.table(
            raw_workflows.get(wname), wkey, {"allowed_models", "components"} | spec.settings
        )
        settings = {
            s: c.positive(raw.get(s), f"{wkey}.{s}", integer=True) for s in sorted(spec.settings)
        }
        if "allowed_models" in raw:
            allowed = c.string_list(raw["allowed_models"], f"{wkey}.allowed_models")
            for i, alias in enumerate(allowed):
                if not catalog.is_allowed(alias):
                    c.fail(f"{wkey}.allowed_models[{i}]", f"存在しないエイリアスです: {alias!r}")
        else:
            allowed = catalog.ids()
        allowed_cores = {catalog.get(a).core for a in allowed}  # type: ignore[union-attr]
        raw_components = c.table(raw.get("components"), f"{wkey}.components", spec.components)
        components: dict[str, ComponentConfig] = {}
        for cname in sorted(spec.components):
            components[cname] = _component(
                c,
                catalog,
                cores,
                raw_components.get(cname),
                f"{wkey}.components.{cname}",
                cname,
                allowed_cores,
            )
        result[wname] = WorkflowConfig(wname, allowed, settings, components)

    # --- [git]（省略可） ---
    raw_git = c.table(data.get("git", {}), "git", {"commit_branch_prefixes"})
    prefixes = DEFAULT_COMMIT_BRANCH_PREFIXES
    if "commit_branch_prefixes" in raw_git:  # 空の配列・空文字は拒む（全ブランチで動いてしまう）
        prefixes = c.string_list(raw_git["commit_branch_prefixes"], "git.commit_branch_prefixes")

    return Config(path, catalog, result, core_configs, providers, cores, prefixes)


def _installed_specs(c: Checker, raw_workflows: dict[str, Any]) -> dict[str, WorkflowSpec]:
    """設定に書かれたワークフローの spec。書かれていないものは、宣言が壊れていても起動を止めない。"""
    points = discover()
    specs: dict[str, WorkflowSpec] = {}
    for name in raw_workflows:
        if name not in points:
            known = ", ".join(points) or "なし"
            c.fail(f"workflows.{name}", f"未登録のワークフローです（登録済み: {known}）")
        specs[name] = load_entry(points[name]).spec
    return specs


def _component(
    c: Checker,
    catalog: ModelCatalog,
    cores: dict[str, Core],
    raw: Any,
    key: str,
    name: str,
    allowed_cores: set[str],
) -> ComponentConfig:
    raw = c.table(raw, key, {"model", "limits", "options"})
    model = None
    if "model" in raw:
        model = c.string(raw["model"], f"{key}.model")
        if not catalog.is_allowed(model):
            c.fail(f"{key}.model", f"存在しないエイリアスです: {model!r}")
    usable = allowed_cores | {catalog.get(model or catalog.default_id).core}  # type: ignore[union-attr]

    def per_core(
        table_key: str, required: frozenset[str] | set[str], extra: set[str]
    ) -> dict[str, dict]:
        tkey = f"{key}.{table_key}"
        table = c.table(raw.get(table_key, {}), tkey)
        out: dict[str, dict] = {}
        for k, v in table.items():
            if k in extra:
                continue
            if k not in cores:
                c.fail(
                    f"{tkey}.{k}",
                    f"カタログで使われていないコアです（使えるコア: {', '.join(sorted(usable))}）",
                )
            out[k] = c.table(v, f"{tkey}.{k}")
        for k in sorted(required - out.keys()):
            c.fail(
                f"{tkey}.{k}",
                f"コア {k} の上限が必要です（model と allowed_models で使いうるため）",
            )
        return out

    raw_limits = per_core("limits", usable, {"timeout_seconds"})
    timeout = float(
        c.positive(
            c.table(raw.get("limits"), f"{key}.limits").get("timeout_seconds"),
            f"{key}.limits.timeout_seconds",
        )
    )
    raw_options = per_core("options", set(), set())
    limits = {k: cores[k].parse_limits(v, c, f"{key}.limits.{k}") for k, v in raw_limits.items()}
    options = {
        k: cores[k].parse_options(raw_options.get(k, {}), c, f"{key}.options.{k}")
        for k in sorted(usable | raw_options.keys())
    }
    return ComponentConfig(name, model, timeout, limits, options, frozenset(usable))


# --- タスクの model の検証（todo 系が todo.json の読み込み時と RESULT の適用時に使う） ---


def normalize_model(
    value: Any, fallback: str | None, catalog: ModelCatalog
) -> tuple[str | None, str | None]:
    """catalog は Config.allowed_catalog(workflow) を渡す。戻り値は (エイリアス, エラー文)。
    値が空なら fallback を返す（fallback が None なら (None, None) で、「model を持たない」を表す）。
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return fallback, None
    if not isinstance(value, str):
        return None, f"model は文字列である必要があります: {value!r}"
    alias = value.strip()
    if not catalog.is_allowed(alias):
        return (
            None,
            f"不明な model: {alias!r}（許可: {catalog.allowed_text()}）。実 ID はカタログの id に書いてください",
        )
    return alias, None


def resolve_task_model(
    task: dict | None, fallback: str | None, catalog: ModelCatalog
) -> tuple[str | None, str | None]:
    return normalize_model(task.get("model") if task else None, fallback, catalog)


def invalid_tasks_model_error(tasks: list, catalog: ModelCatalog) -> str | None:
    for task in tasks:
        if isinstance(task, dict):
            _, err = normalize_model(task.get("model"), catalog.default_id, catalog)
            if err:
                return f"id={task.get('id')} {err}"
    return None
