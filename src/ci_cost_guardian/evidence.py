"""Evidence & Recommendation Engine: garante evidências reais e premissas explícitas."""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Any

from ci_cost_guardian.i18n import tr
from ci_cost_guardian.models import (
    EvidenceBundle,
    EvidenceLocation,
    Finding,
    RepositoryContext,
    Workflow,
    WorkflowContext,
)

MAX_SNIPPET_LINES = 15


def _slice_lines(
    workflow: Workflow,
    start_line: int,
    end_line: int,
) -> tuple[int, int, str]:
    clipped_end = min(end_line, start_line + MAX_SNIPPET_LINES - 1, len(workflow.raw_lines))
    snippet = "\n".join(workflow.raw_lines[start_line - 1 : clipped_end])
    return start_line, clipped_end, snippet


def _span_for_yaml_path(
    workflow: Workflow,
    yaml_path: str,
    fallback_line: int | None,
) -> tuple[int | None, int | None, str]:
    """Obtém o intervalo real do nó YAML via node_spans, com fallback literal seguro."""
    if not workflow.raw_lines:
        return None, None, ""

    span = workflow.node_spans.get(yaml_path)
    if span is not None:
        return _slice_lines(workflow, span[0], span[1])

    if fallback_line is not None and 1 <= fallback_line <= len(workflow.raw_lines):
        end = min(len(workflow.raw_lines), fallback_line + 2)
        return _slice_lines(workflow, fallback_line, end)

    return None, None, ""


def _resolve_locations(
    finding: Finding,
    workflow: Workflow,
) -> tuple[EvidenceLocation, ...]:
    """Resolve 1..N localizações YAML exatas que sustentam a conclusão da regra."""
    rid = finding.rule_id
    locs: list[EvidenceLocation] = []

    if rid == "CCG001":
        target_path = (
            "concurrency"
            if "concurrency" in workflow.node_spans and finding.location == "concurrency"
            else finding.location
        )
        ls, le, snip = _span_for_yaml_path(workflow, target_path, finding.line_number)
        locs.append(
            EvidenceLocation(
                file_path=finding.file_path,
                yaml_path=target_path,
                line_start=ls,
                line_end=le,
                snippet=snip,
            )
        )

    elif rid == "CCG004":
        # `location` em CCG004 tem formato `jobs.<id>.steps[i] (...)`
        m = re.match(r"^(jobs\.[^.]+)\.steps\[(\d+)\]", finding.location)
        yaml_path = f"{m.group(1)}.steps.{m.group(2)}" if m else finding.location
        ls, le, snip = _span_for_yaml_path(workflow, yaml_path, finding.line_number)
        locs.append(
            EvidenceLocation(
                file_path=finding.file_path,
                yaml_path=yaml_path,
                line_start=ls,
                line_end=le,
                snippet=snip,
            )
        )

    elif rid == "CCG005":
        for ev_path in ("on.push", "on.pull_request"):
            if ev_path in workflow.node_spans:
                ls, le, snip = _span_for_yaml_path(workflow, ev_path, finding.line_number)
                locs.append(
                    EvidenceLocation(
                        file_path=finding.file_path,
                        yaml_path=ev_path,
                        line_start=ls,
                        line_end=le,
                        snippet=snip,
                    )
                )
        if not locs:
            ls, le, snip = _span_for_yaml_path(workflow, finding.location, finding.line_number)
            locs.append(
                EvidenceLocation(
                    file_path=finding.file_path,
                    yaml_path=finding.location,
                    line_start=ls,
                    line_end=le,
                    snippet=snip,
                )
            )

    elif rid == "CCG007":
        # `location` em CCG007 tem formato `jobs (job_a, job_b)`
        m = re.match(r"^jobs \((.+)\)$", finding.location)
        job_ids = [j.strip() for j in m.group(1).split(",")] if m else []
        for jid in job_ids:
            jpath = f"jobs.{jid}"
            jobj = workflow.jobs.get(jid)
            jline = jobj.line_number if jobj else finding.line_number
            ls, le, snip = _span_for_yaml_path(workflow, jpath, jline)
            locs.append(
                EvidenceLocation(
                    file_path=finding.file_path,
                    yaml_path=jpath,
                    line_start=ls,
                    line_end=le,
                    snippet=snip,
                )
            )
        if not locs:
            ls, le, snip = _span_for_yaml_path(workflow, finding.location, finding.line_number)
            locs.append(
                EvidenceLocation(
                    file_path=finding.file_path,
                    yaml_path=finding.location,
                    line_start=ls,
                    line_end=le,
                    snippet=snip,
                )
            )

    else:
        ls, le, snip = _span_for_yaml_path(workflow, finding.location, finding.line_number)
        locs.append(
            EvidenceLocation(
                file_path=finding.file_path,
                yaml_path=finding.location,
                line_start=ls,
                line_end=le,
                snippet=snip,
            )
        )

    return tuple(locs)


def _build_derived_facts_and_assumptions(
    finding: Finding,
    workflow_ctx: WorkflowContext,
    repo_ctx: RepositoryContext,
) -> tuple[dict[str, Any], tuple[str, ...]]:
    rid = finding.rule_id
    facts: dict[str, Any] = {
        "rule_id": rid,
        "workflow_events": list(workflow_ctx.triggers.events),
    }
    assumptions: list[str] = []

    if rid == "CCG001":
        conc = workflow_ctx.workflow.concurrency
        facts["has_workflow_concurrency"] = conc is not None
        if conc is not None:
            facts["cancel_in_progress"] = conc.cancel_in_progress
        if finding.category in {"contextual_heuristic", "informational"}:
            assumptions.append(
                tr(
                    "The team may require a full run for each commit in a pull request.",
                    "A análise estática não sabe se a equipe exige execução completa de todos os commits de um PR.",
                )
            )

    elif rid == "CCG002":
        assumptions.extend(
            [
                tr(
                    "External scripts may require native tools even when the YAML has no platform hints.",
                    "A ausência de palavras-chave nativas no YAML não garante compatibilidade com Linux; scripts externos não são inspecionados.",
                ),
                tr(
                    "Relative cost depends on run frequency and duration.",
                    "O custo relativo depende da duração real e da frequência de disparo do job.",
                ),
            ]
        )

    elif rid == "CCG003":
        facts["github_default_timeout_minutes"] = 360
        assumptions.append(
            tr(
                "The YAML contains no historical duration. The usual GitHub Actions job timeout is 360 minutes.",
                "O YAML não informa a duração média histórica do job; o limite padrão do GitHub Actions é 360 minutos.",
            )
        )

    elif rid == "CCG004":
        assumptions.append(
            tr(
                "A repository or organization policy may already set retention.",
                "O repositório ou organização pode já definir uma política global de retenção de artefatos.",
            )
        )

    elif rid == "CCG005":
        facts["push_branches"] = list(workflow_ctx.triggers.push_branches)
        facts["pr_branches"] = list(workflow_ctx.triggers.pr_branches)
        facts["repository_partial"] = repo_ctx.is_partial
        assumptions.extend(
            [
                tr(
                    "Assumes some pushes to feature branches have open pull requests.",
                    "Assume que commits enviados em branches sem filtro de integração também possuem Pull Request aberto.",
                ),
                tr(
                    "Branch protection and required checks are outside the YAML.",
                    "Regras de Branch Protection e checks obrigatórios externos ao YAML não são visíveis offline.",
                ),
            ]
        )

    elif rid == "CCG006":
        job_key = finding.location.split(".")[1] if finding.location.startswith("jobs.") else ""
        job_ctx = workflow_ctx.jobs.get(job_key)
        if job_ctx is not None:
            facts["effective_combinations"] = job_ctx.matrix.effective_combinations
            facts["fail_fast"] = job_ctx.matrix.fail_fast
        facts["has_path_filter_step"] = workflow_ctx.has_path_filter_step
        assumptions.extend(
            [
                tr(
                    "The share of documentation-only pull requests is unknown.",
                    "O YAML não revela a proporção de PRs que alteram apenas documentação ou arquivos inertes.",
                ),
                tr(
                    "Check for required status checks before adding `paths-ignore`.",
                    "Adicionar `paths-ignore` exige verificar antes se o workflow é um Required Status Check no GitHub.",
                ),
            ]
        )

    elif rid == "CCG007":
        facts["job_count"] = len(workflow_ctx.jobs)
        assumptions.extend(
            [
                tr(
                    "External scripts and remote reusable workflows are outside this scan.",
                    "Scripts externos (ex.: `./scripts/setup.sh`) e workflows reutilizáveis externos não são inspecionados offline.",
                ),
                tr(
                    "Cache value depends on dependency size and hit rate.",
                    "O benefício do cache depende do tamanho das dependências e da taxa de acerto da chave escolhida.",
                ),
            ]
        )

    elif rid == "CCG008":
        assumptions.append(
            tr(
                "Tags and branches can move. No remote reference or publisher was verified.",
                "Tags e branches podem mudar. Nenhuma referência ou autoria foi verificada remotamente.",
            )
        )

    if repo_ctx.is_partial:
        assumptions.append(
            tr(
                f"Partial analysis. Failed to parse {repo_ctx.parse_error_count} repository files.",
                f"Análise parcial: {repo_ctx.parse_error_count} arquivo(s) do repositório falharam no parsing.",
            )
        )

    return facts, tuple(assumptions)


class EvidenceEngine:
    """Consolida evidências verificáveis, trechos literais e premissas em cada Finding."""

    def enrich(
        self,
        finding: Finding,
        workflow_ctx: WorkflowContext,
        repo_ctx: RepositoryContext,
    ) -> Finding:
        if finding.rule_id == "CCG009" and finding.evidence_bundle:
            return finding
        wf = workflow_ctx.workflow
        locations = _resolve_locations(finding, wf)
        primary_line = (
            locations[0].line_start
            if locations and locations[0].line_start is not None
            else finding.line_number
        )
        derived_facts, assumptions = _build_derived_facts_and_assumptions(
            finding, workflow_ctx, repo_ctx
        )
        bundle = EvidenceBundle(
            summary=finding.evidence,
            locations=locations,
            derived_facts=derived_facts,
            assumptions=assumptions,
        )
        return replace(finding, line_number=primary_line, evidence_bundle=bundle)
