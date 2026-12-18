"""Local CircleCI jobs and orb declarations. No pipeline compilation or orb resolution."""

import re
from collections import Counter
from typing import Any

from ..i18n import tr
from ..models import EvidenceBundle, EvidenceLocation, Finding, Workflow
from ..rules.installs import commands, install_finding

CIRCLE = {
    "CI001": "Repeated installs without explicit caching",
    "CI002": "Long-running command uses the default silence timeout",
    "CI003": "Compute-intensive job uses the default resource class",
    "CI004": "Orb version is not fixed",
    "CI005": "Dynamic pipeline requires review",
}
_PT = {
    "CI001": "Instalações repetidas sem cache explícito",
    "CI002": "Comando longo com limite padrão de inatividade",
    "CI003": "Job intensivo com classe de recursos padrão",
    "CI004": "Versão do orb não fixada",
    "CI005": "Pipeline dinâmico requer revisão",
}
_HEAVY = re.compile(
    r"^(?:npm run build|cargo (?:build|test)|docker build|make(?: build)?|mvn package|go build)\b",
    re.MULTILINE,
)


def _hit(wf: Workflow, path: str, code: str, advice: str) -> Finding:
    """Tie each heuristic to local YAML and identify unsupported sources."""
    title = tr(CIRCLE[code], _PT[code])
    start, end = wf.node_spans[path]
    loc = EvidenceLocation(
        wf.file_path, path, start, end, "\n".join(wf.raw_lines[start - 1 : min(end, start + 14)])
    )
    assumptions = (
        tr(
            "Remote orbs, reusable commands, dynamic parameters and generated continuation configs are not expanded. Runtime limits are unknown.",
            "Orbs remotos, comandos reutilizáveis, parâmetros dinâmicos e continuações não são expandidos. Limites reais desconhecidos.",
        ),
    )
    return Finding(
        rule_id=code,
        category="contextual_heuristic",
        severity="info" if code == "CI005" else "low",
        confidence="medium",
        file_path=wf.file_path,
        location=path,
        line_number=start,
        evidence=f"{path} · {title}",
        title=title,
        explanation=tr(
            "Only explicit settings in this file were checked.",
            "Somente configurações explícitas deste arquivo foram avaliadas.",
        ),
        suggestion=advice,
        change_risk="moderate",
        validation_steps=(
            tr(
                "Inspect the compiled pipeline and compare a branch run before changing defaults.",
                "Confira o pipeline compilado e compare uma execução em branch antes de alterar padrões.",
            ),
        ),
        evidence_bundle=EvidenceBundle(title, (loc,), {"source": "circleci"}, assumptions),
    )


def _scripts(job: dict[str, Any]) -> list[tuple[int, str, bool]]:
    """Read run shortcuts and mappings, ignoring unresolved step invocations."""
    result = []
    for i, step in enumerate(job["steps"]):
        run = step.get("run") if isinstance(step, dict) else None
        body = run.get("command") if isinstance(run, dict) else run
        if isinstance(body, str) and "<<" not in body:
            result.append((i, body, isinstance(run, dict) and bool(run.get("no_output_timeout"))))
    return result


def _ecosystems(script: str) -> set[str]:
    """Count only recognized commands at command boundaries."""
    families = {
        "npm": "node",
        "pnpm": "node",
        "yarn": "node",
        "pip": "python",
        "pip3": "python",
        "poetry": "python",
        "uv": "python",
    }
    return {
        families[cmd[0]]
        for cmd in commands(script)
        if len(cmd) > 1 and cmd[0] in families and cmd[1] in ("install", "ci", "sync")
    }


def analyze_circle(wf: Workflow) -> list[Finding]:
    """Check static declarations independently of other forge contexts."""
    findings = []
    orbs = wf.raw.get("orbs")
    if isinstance(orbs, dict):
        for alias, ref in orbs.items():
            if (
                isinstance(ref, str)
                and "/" in ref
                and not re.fullmatch(r"[^@\s]+@\d+\.\d+\.\d+", ref)
            ):
                findings.append(
                    _hit(
                        wf,
                        f"orbs.{alias}",
                        "CI004",
                        tr(
                            "A floating orb selector can resolve to different code. Verify and pin an exact published version.",
                            "Um seletor variável pode resolver outro código. Confira e fixe uma versão exata publicada.",
                        ),
                    )
                )
    if wf.raw.get("setup") is True:
        findings.append(
            _hit(
                wf,
                "setup",
                "CI005",
                tr(
                    "Review the generated continuation separately.",
                    "Revise a continuação gerada separadamente.",
                ),
            )
        )
    jobs = wf.raw.get("jobs")
    if not isinstance(jobs, dict):
        return findings
    rows = []
    repeats: Counter[str] = Counter()
    for name, job in jobs.items():
        if not isinstance(job, dict) or not isinstance(job.get("steps"), list):
            continue
        scripts = _scripts(job)
        families = set().union(*(_ecosystems(s) for _, s, _ in scripts))
        repeats.update(families)
        rows.append((name, job, scripts, families))
    for name, job, scripts, families in rows:
        base = f"jobs.{name}"
        cached = any(
            isinstance(step, dict) and ("save_cache" in step or "restore_cache" in step)
            for step in job["steps"]
        )
        if not cached and any(repeats[k] >= 2 for k in families):
            findings.append(
                _hit(
                    wf,
                    base,
                    "CI001",
                    tr(
                        "Compare a lockfile-keyed restore_cache and save_cache across jobs.",
                        "Compare restore_cache e save_cache com chave baseada no lockfile.",
                    ),
                )
            )
        heavy = False
        for i, script, limited in scripts:
            path = f"{base}.steps.{i}.run"
            install = install_finding(wf, path, script)
            if install:
                findings.append(install)
            if _HEAVY.search(script):
                heavy = True
                if not limited:
                    findings.append(
                        _hit(
                            wf,
                            path,
                            "CI002",
                            tr(
                                "Check quiet build intervals before setting no_output_timeout. This limits silence, not total duration.",
                                "Meça períodos sem saída antes de definir no_output_timeout. Esse limite controla inatividade.",
                            ),
                        )
                    )
        if (
            heavy
            and not job.get("resource_class")
            and "executor" not in job
            and any(k in job for k in ("docker", "machine", "macos"))
        ):
            findings.append(
                _hit(
                    wf,
                    base,
                    "CI003",
                    tr(
                        "Measure CPU and memory before choosing an explicit resource_class.",
                        "Meça CPU e memória antes de escolher resource_class.",
                    ),
                )
            )
    return findings
