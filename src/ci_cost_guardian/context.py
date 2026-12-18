"""Context Engine: constrói contextos imutáveis intra e inter-workflow (v0.2)."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from itertools import product
from pathlib import Path
from typing import Any

from ci_cost_guardian.models import (
    AnalysisError,
    DependencyGraph,
    Job,
    JobContext,
    MatrixProfile,
    RepositoryContext,
    TriggerProfile,
    Workflow,
    WorkflowContext,
)

WORKFLOW_ROOTS = (".github", ".gitea", ".forgejo")
DEPLOY_NAME_TOKENS = ("deploy", "release", "publish", "production", "staging")
DEPLOY_ACTION_PREFIXES = (
    "aws-actions/",
    "azure/",
    "google-github-actions/deploy-",
    "peaceiris/actions-gh-pages",
    "jamesives/github-pages-deploy-action",
    "softprops/action-gh-release",
)
CACHE_ACTION_PREFIXES = (
    "actions/cache",
    "swatinem/rust-cache",
    "determinatesystems/magic-nix-cache",
)
SETUP_CACHE_ACTIONS = (
    "actions/setup-node",
    "actions/setup-python",
    "actions/setup-go",
    "actions/setup-java",
    "actions/setup-dotnet",
)
PATH_FILTER_ACTION_PREFIXES = (
    "dorny/paths-filter",
    "tj-actions/changed-files",
)


def _contains_expression(value: Any) -> bool:
    if isinstance(value, str):
        return "${{" in value and "}}" in value
    if isinstance(value, list):
        return any(_contains_expression(item) for item in value)
    if isinstance(value, dict):
        return any(_contains_expression(k) or _contains_expression(v) for k, v in value.items())
    return False


def _is_truthy_flag(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() == "true"
    return False


def _build_trigger_profile(workflow: Workflow) -> TriggerProfile:
    triggers = workflow.triggers
    push_cfg = triggers.get("push")
    pr_cfg = triggers.get("pull_request")
    return TriggerProfile(
        events=tuple(triggers.keys()),
        has_push="push" in triggers,
        has_pull_request="pull_request" in triggers,
        has_pull_request_target="pull_request_target" in triggers,
        has_schedule="schedule" in triggers,
        has_workflow_dispatch="workflow_dispatch" in triggers,
        has_release="release" in triggers,
        has_workflow_call="workflow_call" in triggers,
        push_branches=tuple(push_cfg.branches or ()) if push_cfg else (),
        push_branches_ignore=tuple(push_cfg.branches_ignore or ()) if push_cfg else (),
        push_tags=tuple(push_cfg.tags or ()) if push_cfg else (),
        push_tags_ignore=tuple(push_cfg.tags_ignore or ()) if push_cfg else (),
        push_paths=tuple(push_cfg.paths or ()) if push_cfg else (),
        push_paths_ignore=tuple(push_cfg.paths_ignore or ()) if push_cfg else (),
        pr_branches=tuple(pr_cfg.branches or ()) if pr_cfg else (),
        pr_branches_ignore=tuple(pr_cfg.branches_ignore or ()) if pr_cfg else (),
        pr_paths=tuple(pr_cfg.paths or ()) if pr_cfg else (),
        pr_paths_ignore=tuple(pr_cfg.paths_ignore or ()) if pr_cfg else (),
    )


def _has_invalid_needs_raw(raw_needs: Any) -> bool:
    if raw_needs is None:
        return False
    if isinstance(raw_needs, str):
        return not raw_needs.strip()
    if isinstance(raw_needs, list):
        return any(not isinstance(item, str) or not item.strip() for item in raw_needs)
    return True


def _analyze_dependency_graph(jobs: Mapping[str, Job]) -> DependencyGraph:
    edges: dict[str, tuple[str, ...]] = {}
    missing_deps: list[tuple[str, str]] = []
    invalid_jobs: list[str] = []

    for job_id, job in jobs.items():
        if _has_invalid_needs_raw(job.raw.get("needs")):
            invalid_jobs.append(job_id)
        valid_refs: list[str] = []
        for dep in job.needs:
            if dep not in jobs:
                missing_deps.append((job_id, dep))
            else:
                valid_refs.append(dep)
        edges[job_id] = tuple(valid_refs)

    state: dict[str, int] = {jid: 0 for jid in jobs}
    stack: list[str] = []
    cycles: list[tuple[str, ...]] = []
    seen_cycle_sets: set[frozenset[str]] = set()

    def _dfs(node: str) -> None:
        state[node] = 1
        stack.append(node)
        for dep in edges.get(node, ()):
            if state[dep] == 0:
                _dfs(dep)
            elif state[dep] == 1:
                idx = stack.index(dep)
                cycle = (*stack[idx:], dep)
                key = frozenset(cycle)
                if key not in seen_cycle_sets:
                    seen_cycle_sets.add(key)
                    cycles.append(cycle)
        stack.pop()
        state[node] = 2

    for jid in jobs:
        if state[jid] == 0:
            _dfs(jid)

    return DependencyGraph(
        edges=edges,
        missing_dependencies=tuple(missing_deps),
        cycles=tuple(cycles),
        invalid_needs_jobs=tuple(invalid_jobs),
    )


def _analyze_matrix(job: Job) -> MatrixProfile:
    raw_strategy = job.raw.get("strategy")
    if isinstance(raw_strategy, str) and _contains_expression(raw_strategy):
        return MatrixProfile(
            is_matrix=True,
            is_dynamic=True,
            effective_combinations=None,
            fail_fast=job.strategy_fail_fast,
            dynamic_reason="strategy uses dynamic expression",
        )

    matrix = job.strategy_matrix
    if matrix is None:
        if isinstance(raw_strategy, dict) and "matrix" in raw_strategy:
            return MatrixProfile(
                is_matrix=True,
                is_dynamic=True,
                effective_combinations=None,
                fail_fast=job.strategy_fail_fast,
                dynamic_reason="matrix uses dynamic expression or non-mapping value",
            )
        return MatrixProfile(is_matrix=False, fail_fast=job.strategy_fail_fast)

    base_keys = [k for k in matrix if k not in {"include", "exclude"}]
    for key in base_keys:
        val = matrix[key]
        if not isinstance(val, list) or not val or _contains_expression(val):
            return MatrixProfile(
                is_matrix=True,
                is_dynamic=True,
                effective_combinations=None,
                fail_fast=job.strategy_fail_fast,
                dynamic_reason=f"matrix axis '{key}' is dynamic or non-static list",
            )

    include_raw = matrix.get("include")
    exclude_raw = matrix.get("exclude")
    if include_raw is not None and (
        not isinstance(include_raw, list) or _contains_expression(include_raw)
    ):
        return MatrixProfile(
            is_matrix=True,
            is_dynamic=True,
            effective_combinations=None,
            fail_fast=job.strategy_fail_fast,
            dynamic_reason="matrix include is dynamic or invalid",
        )
    if exclude_raw is not None and (
        not isinstance(exclude_raw, list) or _contains_expression(exclude_raw)
    ):
        return MatrixProfile(
            is_matrix=True,
            is_dynamic=True,
            effective_combinations=None,
            fail_fast=job.strategy_fail_fast,
            dynamic_reason="matrix exclude is dynamic or invalid",
        )

    combinations: list[dict[str, Any]] = []
    if base_keys:
        axes_values = [matrix[k] for k in base_keys]
        size = 1
        for axis in axes_values:
            size *= len(axis)
            if size * (len(base_keys) + len(include_raw or ()) + len(exclude_raw or ())) > 200_000:
                return MatrixProfile(
                    is_matrix=True,
                    is_dynamic=True,
                    effective_combinations=None,
                    fail_fast=job.strategy_fail_fast,
                    dynamic_reason="matrix expansion limit",
                )
        for combo in product(*axes_values):
            combinations.append(dict(zip(base_keys, combo, strict=True)))

    if exclude_raw:
        filtered: list[dict[str, Any]] = []
        for combo in combinations:
            excluded = any(
                isinstance(rule, dict) and rule and all(combo.get(k) == v for k, v in rule.items())
                for rule in exclude_raw
            )
            if not excluded:
                filtered.append(combo)
        combinations = filtered

    if include_raw:
        for inc in include_raw:
            if not isinstance(inc, dict) or not inc:
                continue
            if inc in combinations:
                continue
            shared_keys = [k for k in base_keys if k in inc]
            if shared_keys:
                matched = [
                    combo
                    for combo in combinations
                    if all(combo.get(k) == inc[k] for k in shared_keys)
                ]
            elif combinations:
                matched = combinations
            else:
                matched = []

            if matched:
                for combo in matched:
                    combo.update(inc)
            else:
                combinations.append(dict(inc))

    return MatrixProfile(
        is_matrix=True,
        is_dynamic=False,
        effective_combinations=len(combinations),
        fail_fast=job.strategy_fail_fast,
    )


def _extract_environment(job: Job) -> tuple[bool, str | None]:
    env = job.environment
    if env is None:
        return False, None
    if isinstance(env, str):
        cleaned = env.strip()
        return (True, cleaned) if cleaned else (False, None)
    if isinstance(env, dict):
        name = env.get("name")
        return True, (str(name).strip() if name is not None else None)
    return False, None


def _detect_deploy_like(job: Job, has_environment: bool) -> bool:
    if has_environment:
        return True
    label = f"{job.id} {job.name or ''}".lower()
    if any(token in label for token in DEPLOY_NAME_TOKENS):
        return True
    for step in job.steps:
        uses = (step.uses or "").lower()
        if any(uses.startswith(prefix) for prefix in DEPLOY_ACTION_PREFIXES):
            return True
    return False


def _detect_ecosystems_cache_and_path_filter(
    job: Job,
) -> tuple[tuple[str, ...], bool, bool]:
    ecosystems: list[str] = []
    has_cache = False
    has_path_filter = False

    def _add_eco(name: str) -> None:
        if name not in ecosystems:
            ecosystems.append(name)

    for step in job.steps:
        uses_lower = (step.uses or "").lower()
        run_lower = (step.run or "").lower()

        if any(uses_lower.startswith(p) for p in CACHE_ACTION_PREFIXES):
            has_cache = True
        if any(uses_lower.startswith(p) for p in SETUP_CACHE_ACTIONS) and step.with_args.get(
            "cache"
        ):
            has_cache = True
        if uses_lower.startswith("ruby/setup-ruby") and _is_truthy_flag(
            step.with_args.get("bundler-cache")
        ):
            has_cache = True
        if uses_lower.startswith("astral-sh/setup-uv") and _is_truthy_flag(
            step.with_args.get("enable-cache")
        ):
            has_cache = True

        if any(uses_lower.startswith(p) for p in PATH_FILTER_ACTION_PREFIXES) or (
            "git diff" in run_lower and ("--name-only" in run_lower or "github_output" in run_lower)
        ):
            has_path_filter = True

        if uses_lower.startswith("actions/setup-node") or any(
            cmd in run_lower
            for cmd in ("npm ci", "npm install", "pnpm install", "yarn install", "bun install")
        ):
            _add_eco("node")
        if uses_lower.startswith(("actions/setup-python", "astral-sh/setup-uv")) or any(
            cmd in run_lower
            for cmd in ("pip install", "poetry install", "uv sync", "pipenv install")
        ):
            _add_eco("python")
        if uses_lower.startswith("dtolnay/rust-toolchain") or any(
            cmd in run_lower for cmd in ("cargo build", "cargo test", "cargo check")
        ):
            _add_eco("rust")
        # "cargo test" and "cargo build" are Rust commands, not Go setup.
        if uses_lower.startswith("actions/setup-go") or re.search(
            r"\bgo[ \t]+(?:test|build|mod[ \t]+download)\b", run_lower
        ):
            _add_eco("go")
        if uses_lower.startswith("ruby/setup-ruby") or "bundle install" in run_lower:
            _add_eco("ruby")
        if uses_lower.startswith("actions/setup-java") or any(
            cmd in run_lower for cmd in ("mvn ", "gradle ", "./gradlew")
        ):
            _add_eco("java")

    return tuple(ecosystems), has_cache, has_path_filter


def build_workflow_context(workflow: Workflow) -> WorkflowContext:
    """Constrói um WorkflowContext imutável a partir de um Workflow normalizado."""
    triggers = _build_trigger_profile(workflow)
    dep_graph = _analyze_dependency_graph(workflow.jobs)

    job_contexts: dict[str, JobContext] = {}
    reusable_calls: list[str] = []
    wf_has_env = False
    wf_deploy_like = False
    wf_path_filter = False

    for job_id, job in workflow.jobs.items():
        has_env, env_name = _extract_environment(job)
        deploy_like = _detect_deploy_like(job, has_env)
        matrix = _analyze_matrix(job)
        ecosystems, has_cache, has_path_filter = _detect_ecosystems_cache_and_path_filter(job)
        uses_event_name = isinstance(job.if_condition, str) and (
            "github.event_name" in job.if_condition
        )

        if has_env:
            wf_has_env = True
        if deploy_like:
            wf_deploy_like = True
        if has_path_filter:
            wf_path_filter = True
        if job.is_reusable_call and job.uses:
            reusable_calls.append(job.uses)

        job_contexts[job_id] = JobContext(
            job=job,
            needs=tuple(job.needs),
            has_environment=has_env,
            environment_name=env_name,
            is_deploy_like=deploy_like,
            matrix=matrix,
            ecosystems=ecosystems,
            has_cache=has_cache,
            has_path_filter_step=has_path_filter,
            uses_event_name_condition=uses_event_name,
        )

    return WorkflowContext(
        workflow=workflow,
        triggers=triggers,
        jobs=job_contexts,
        dependency_graph=dep_graph,
        has_environment=wf_has_env,
        is_deploy_like=wf_deploy_like,
        reusable_calls=tuple(reusable_calls),
        has_path_filter_step=wf_path_filter,
    )


def _normalize_workflow_suffix(path_str: str) -> str:
    return Path(path_str).as_posix()


def build_repository_context(
    target: str,
    workflows: Sequence[Workflow],
    errors: Sequence[AnalysisError] = (),
) -> RepositoryContext:
    """Constrói um RepositoryContext imutável com todos os workflows válidos disponíveis."""
    wf_contexts = tuple(build_workflow_context(wf) for wf in workflows)
    by_path: dict[str, WorkflowContext] = {
        _normalize_workflow_suffix(ctx.workflow.file_path): ctx for ctx in wf_contexts
    }

    by_local_ref: dict[str, WorkflowContext] = {}
    for path_key, ctx in by_path.items():
        path = Path(path_key)
        forge = path.parent.parent.name if path.parent.name == "workflows" else ""
        if forge not in WORKFLOW_ROOTS:
            forge = ".github"
        by_local_ref[f"./{forge}/workflows/{path.name}"] = ctx

    reusable_targets: dict[str, list[str]] = {}
    unresolved: list[tuple[str, str]] = []

    for ctx in wf_contexts:
        caller_path = ctx.workflow.file_path
        for call in ctx.reusable_calls:
            if call.startswith("./"):
                reusable_targets.setdefault(call, []).append(caller_path)
                if call not in by_local_ref:
                    unresolved.append((caller_path, call))

    return RepositoryContext(
        target=target,
        workflows=wf_contexts,
        workflows_by_path=by_path,
        reusable_targets={k: tuple(v) for k, v in reusable_targets.items()},
        unresolved_reusable_calls=tuple(unresolved),
        parse_error_count=len(errors),
        is_partial=len(errors) > 0,
    )
