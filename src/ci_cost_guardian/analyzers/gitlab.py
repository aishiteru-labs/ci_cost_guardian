"""Conservative checks on explicit GitLab jobs. Never expand includes or scripts."""

import re
from collections import Counter
from math import prod
from typing import Any

from ci_cost_guardian.i18n import tr
from ci_cost_guardian.models import EvidenceBundle, EvidenceLocation, Finding, Workflow
from ci_cost_guardian.rules.installs import install_finding

DESCRIPTIONS = {
    "GL001": "GitLab job has no explicit timeout",
    "GL002": "GitLab job could allow cancellation of obsolete work",
    "GL003": "Expensive GitLab job lacks a path filter",
    "GL004": "Repeated dependency installation without a GitLab cache",
}

_INSTALL = {
    "node": r"(?:npm (?:install|ci)\b|pnpm (?:install|i)\b|yarn(?: install\b|$| +--))",
    "python": r"(?:(?:python3? -m )?pip3? install|poetry install|uv sync)\b",
    "go": r"go mod download\b",
    "rust": r"cargo fetch\b",
}
_DEPLOY = re.compile(
    r"deploy|release|publish|production|terraform apply|kubectl|helm upgrade|docker push|migration|rollout|provision|destroy|upload|promote|staging",
    re.IGNORECASE,
)
_BUILD = re.compile(
    r"^(?:npm (?:run build|test)|cargo (?:test|build)|go (?:build|test)|docker build|mvn (?:test|package)|make(?: build)?|pytest)\b",
    re.MULTILINE,
)


def _commands(value: object) -> str:
    """Read literal script items only."""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        return "\n".join(s.strip() for s in value if isinstance(s, str))
    return ""


def _defaults(root: dict, job: dict) -> dict:
    """Apply a job’s default inheritance selection."""
    inherit = job.get("inherit", {})
    choice = inherit.get("default", True) if isinstance(inherit, dict) else inherit
    defaults = root.get("default", {})
    if choice is False or not isinstance(defaults, dict):
        return {}
    return {
        k: v
        for k, v in defaults.items()
        if choice is True or isinstance(choice, list) and k in choice
    }


def _parallel(value: object) -> int:
    """Estimate static parallel width without generating jobs."""
    if isinstance(value, int):
        return value
    if not isinstance(value, dict) or not isinstance(value.get("matrix"), list):
        return 1
    return sum(
        prod(len(v) if isinstance(v, list) else 1 for v in row.values())
        for row in value["matrix"]
        if isinstance(row, dict) and row
    )


def _broad(job: dict) -> bool:
    """Restrict path advice to recognizable broad trigger conditions."""
    if any(k in job for k in ("only", "except", "changes")):
        return False
    rules = job.get("rules", [])
    if not isinstance(rules, list):
        return False
    for rule in rules:
        if not isinstance(rule, dict) or "changes" in rule or "exists" in rule:
            return False
        if "if" in rule and not re.fullmatch(
            r"""\s*\$CI_PIPELINE_SOURCE\s*==\s*['"](?:push|merge_request_event)['"]\s*""",
            str(rule["if"]),
        ):
            return False
        if rule.get("when") in ("manual", "delayed", "never"):
            return False
    return True


def analyze_gitlab(wf: Workflow) -> list[Finding]:
    """Collect explicit local jobs before checking repeated installs."""
    root = wf.raw
    jobs = {}
    repeats = Counter()
    for name, job in root.items():
        if (
            not isinstance(name, str)
            or name.startswith(".")
            or name
            in {
                "default",
                "workflow",
                "variables",
                "stages",
                "include",
                "services",
                "image",
                "cache",
                "spec",
                "before_script",
                "after_script",
            }
        ):
            continue
        if (
            not isinstance(job, dict)
            or "extends" in job
            or "trigger" in job
            or job.get("when") in ("never", "manual", "delayed")
        ):
            continue
        script = _commands(job.get("script"))
        if not script:
            continue
        config = {**_defaults(root, job), **job}
        commands = _commands(config.get("before_script", root.get("before_script"))) + "\n" + script
        ecosystems = [
            eco
            for eco, pattern in _INSTALL.items()
            if any(
                re.match(pattern, line) and "--no-index" not in line
                for line in commands.splitlines()
            )
        ]
        repeats.update(ecosystems)
        jobs[name] = config, commands, ecosystems

    results = []
    for name, (job, commands, ecosystems) in jobs.items():
        results.extend(_analyze_job(wf, name, job, commands, ecosystems, repeats))
    return results


def _analyze_job(
    wf: Workflow,
    name: str,
    job: dict[str, Any],
    commands: str,
    ecosystems: list[str],
    repeats: Counter[str],
) -> list[Finding]:
    """Attach the local job and its inherited configuration assumptions."""
    root = wf.raw
    results = []
    start, end = wf.node_spans[name]
    snippet = "\n".join(wf.raw_lines[start - 1 : end])
    loc = EvidenceLocation(wf.file_path, name, start, end, snippet)
    assumptions = [
        tr(
            "Only local declarations are visible. Includes and project or runner settings may change the effective job.",
            "Apenas declarações locais são visíveis. Includes e configurações do projeto ou runner podem alterar o job efetivo.",
        )
    ]

    if "include" in root:
        assumptions.append(
            tr(
                "Includes were skipped, including remote and dynamic paths. Verify merged configuration in CI Lint.",
                "Includes remotos e dinâmicos foram ignorados. Confira a configuração mesclada no CI Lint.",
            )
        )

    def emit(
        code: str, pt_title: str, detail: str, fix: str, verify: str, risk: str = "moderate"
    ) -> None:
        """Attach common evidence for a GitLab heuristic."""
        title = tr(DESCRIPTIONS[code], pt_title)
        evidence = f"{name} · {title}"
        results.append(
            Finding(
                rule_id=code,
                category="contextual_heuristic",
                severity="low",
                confidence="medium",
                file_path=wf.file_path,
                location=name,
                line_number=start,
                evidence=evidence,
                title=evidence,
                explanation=detail,
                suggestion=fix,
                change_risk=risk,
                validation_steps=(verify,),
                evidence_bundle=EvidenceBundle(
                    evidence,
                    (loc,),
                    {"job": name, "includes_skipped": "include" in root},
                    tuple(assumptions),
                ),
            )
        )

    install = install_finding(wf, f"{name}.script", _commands(job["script"]))
    if install:
        results.append(install)

    if not job.get("timeout"):
        emit(
            "GL001",
            "Job sem timeout explícito",
            tr(
                "The effective limit may come from runner or project settings.",
                "O limite pode vir do runner ou do projeto.",
            ),
            tr(
                "Consider a job timeout with headroom for slower runs.",
                "Considere um timeout com margem para execuções lentas.",
            ),
            tr(
                "Compare recent durations and runner limits.",
                "Compare durações recentes e limites do runner.",
            ),
            "safe",
        )

    sensitive = (
        "environment" in job
        or "release" in job
        or "resource_group" in job
        or _DEPLOY.search(
            f"{name} {job.get('stage', '')} {commands} {_commands(job.get('after_script'))}"
        )
    )
    rules = job.get("rules") or []
    if (
        not sensitive
        and job.get("interruptible") in (None, False)
        and isinstance(rules, list)
        and not any(
            isinstance(r, dict) and ("interruptible" in r or r.get("when") == "manual")
            for r in rules
        )
    ):
        emit(
            "GL002",
            "Avalie o cancelamento de jobs obsoletos",
            tr(
                "New commits may supersede this job. External side effects are unknown.",
                "Novos commits podem substituir este job. Efeitos externos são desconhecidos.",
            ),
            tr(
                "Use interruptible: true only for safely restartable work.",
                "Use interruptible: true apenas para tarefas que possam reiniciar com segurança.",
            ),
            tr(
                "Check auto-cancel settings and test cancellation on a branch.",
                "Confira o cancelamento automático e teste em uma branch.",
            ),
        )

    workflow = root.get("workflow", {})
    if (
        not sensitive
        and (_parallel(job.get("parallel")) >= 4 or _BUILD.search(commands))
        and _broad(job)
        and isinstance(workflow, dict)
        and _broad(workflow)
    ):
        emit(
            "GL003",
            "Job pesado sem filtro de caminhos",
            tr(
                "Unrelated pushes or merge requests may trigger a build or parallel fan-out.",
                "Pushes ou merge requests sem relação podem iniciar builds ou jobs paralelos.",
            ),
            tr(
                "Consider rules:changes for relevant files and shared dependencies.",
                "Avalie rules:changes para arquivos relevantes e dependências compartilhadas.",
            ),
            tr(
                "Simulate both documentation and code changes in CI Lint.",
                "Simule alterações em documentação e código no CI Lint.",
            ),
        )
    missing = [eco for eco in ecosystems if repeats[eco] >= 2]
    if missing and not job.get("cache", root.get("cache")):
        emit(
            "GL004",
            "Instalação repetida sem cache",
            tr(
                "Multiple jobs install dependencies. The runner may already reuse downloads.",
                "Vários jobs instalam dependências. O runner pode já reutilizar downloads.",
            )
            + " ("
            + ", ".join(missing)
            + ")",
            tr(
                "Consider a lockfile-keyed dependency cache.",
                "Avalie um cache de dependências com chave baseada no lockfile.",
            ),
            tr(
                "Compare cold and warm jobs and check cache isolation.",
                "Compare jobs com e sem cache e confira o isolamento.",
            ),
        )
    return results
