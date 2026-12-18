"""Risk Analyzer: separa gravidade do desperdício (severity) do risco da mudança (change_risk)."""

from __future__ import annotations

from dataclasses import replace

from ci_cost_guardian.i18n import tr
from ci_cost_guardian.models import (
    ChangeRisk,
    Finding,
    RepositoryContext,
    WorkflowContext,
)

PROTECTED_BRANCH_TOKENS = ("main", "master", "prod", "production", "release", "staging")


def _has_protected_push_target(workflow_ctx: WorkflowContext) -> bool:
    triggers = workflow_ctx.triggers
    if triggers.push_tags:
        return True
    for branch in triggers.push_branches:
        low = branch.lower()
        if any(tok in low for tok in PROTECTED_BRANCH_TOKENS):
            return True
    return False


class RiskAnalyzer:
    """Avalia risco operacional de aplicar cada recomendação no contexto completo do workflow."""

    def assess(
        self,
        finding: Finding,
        workflow_ctx: WorkflowContext,
        repo_ctx: RepositoryContext,
    ) -> Finding:
        change_risk: ChangeRisk = finding.change_risk
        risk_notes = finding.risk_notes
        expected_impact = finding.expected_impact
        validation_steps = finding.validation_steps
        confidence = finding.confidence

        rid = finding.rule_id
        is_sensitive_pipeline = (
            workflow_ctx.is_deploy_like
            or workflow_ctx.has_environment
            or _has_protected_push_target(workflow_ctx)
        )

        if rid == "CCG001":
            expected_impact = tr(
                "Can stop obsolete runs after new commits arrive on the same pull request.",
                "Reduz execuções concorrentes obsoletas quando novos commits chegam ao mesmo PR.",
            )
            if is_sensitive_pipeline:
                change_risk = "high"
                risk_notes = tr(
                    "Deployment, environment or protected ref detected. Unconditional cancellation could interrupt a deployment and leave infrastructure partially updated.",
                    "Workflow envolve deploy, environment ou branch/tag protegida. "
                    "Ativar `cancel-in-progress: true` de forma incondicional pode abortar "
                    "deploys em andamento ou deixar infraestrutura em estado parcial.",
                )
                validation_steps = (
                    tr(
                        "Limit cancellation to pull requests (`${{ github.event_name == 'pull_request' }}`).",
                        "Restrinja o cancelamento apenas a PRs (`${{ github.event_name == 'pull_request' }}`).",
                    ),
                    tr(
                        "Keep `cancel-in-progress: false` for deployment jobs.",
                        "Confirme que jobs de deploy/environment mantêm `cancel-in-progress: false`.",
                    ),
                )
            elif finding.category == "config_verifiable" and finding.severity == "high":
                change_risk = "moderate"
                risk_notes = tr(
                    "A static group may intentionally serialize access to a shared resource.",
                    "Verifique antes se a chave `group` estática foi usada intencionalmente "
                    "para serializar acesso a um ambiente ou recurso compartilhado.",
                )
                validation_steps = (
                    tr(
                        "Confirm that unrelated pull requests can run in parallel.",
                        "Confirme se PRs distintos devem rodar em paralelo.",
                    ),
                    tr(
                        "Include `${{ github.ref }}` or `${{ github.event.pull_request.number }}` in the group.",
                        "Inclua `${{ github.ref }}` ou `${{ github.event.pull_request.number }}` no `group`.",
                    ),
                )
            else:
                change_risk = "safe"
                risk_notes = tr(
                    "For pull request checks without deployments, only the latest commit may need a result.",
                    "Em workflows exclusivos de PR sem deploy, cancelar runs antigos do mesmo PR "
                    "preserva apenas o resultado do commit mais recente.",
                )
                validation_steps = (
                    tr(
                        "Check for steps that persist external state.",
                        "Verifique se nenhum step do PR publica estado externo persistente.",
                    ),
                    tr(
                        "Push two commits in succession to a draft pull request.",
                        "Teste abrindo dois commits seguidos em um PR de rascunho.",
                    ),
                )

        elif rid == "CCG002":
            expected_impact = tr(
                "Linux may use fewer weighted minutes for platform-independent jobs.",
                "Executar jobs agnósticos de SO em runners Linux reduz consumo de multiplicador "
                "de minutos quando não há dependência nativa.",
            )
            change_risk = "moderate"
            risk_notes = tr(
                "Scripts, tools, symbolic links and paths may depend on macOS or Windows.",
                "Scripts externos, ferramentas de linha de comando, symlinks ou caminhos de arquivo "
                "podem depender silenciosamente de macOS ou Windows.",
            )
            validation_steps = (
                tr(
                    "Inspect scripts called by `run` steps for platform-specific binaries.",
                    "Inspecione scripts chamados pelos steps `run:` em busca de binários específicos de SO.",
                ),
                tr(
                    "Test on `ubuntu-latest` before retiring the original runner.",
                    "Valide o job em um PR usando `ubuntu-latest` antes de remover o runner original.",
                ),
            )

        elif rid == "CCG003":
            expected_impact = tr(
                "Limits the time a stalled job can occupy a runner.",
                "Limita o impacto de jobs travados antes de atingirem o teto padrão de 360 minutos.",
            )
            change_risk = "safe"
            risk_notes = tr(
                "Short limits can interrupt legitimate work during slow runs.",
                "Definir um `timeout-minutes` muito abaixo da duração normal pode interromper "
                "execuções legítimas em picos de lentidão.",
            )
            validation_steps = (
                tr(
                    "Check recent job durations and leave headroom for slower runs.",
                    "Consulte a duração recente do job e defina margem segura (ex.: 2x o tempo típico).",
                ),
            )

        elif rid == "CCG004":
            expected_impact = tr(
                "Can shorten storage time for temporary artifacts.",
                "Evita retenção prolongada desnecessária de artefatos temporários de CI.",
            )
            change_risk = "safe"
            risk_notes = tr(
                "Audit reports and release builds may require longer retention.",
                "Alguns artefatos (relatórios de auditoria ou builds de release) podem exigir "
                "retenção maior por política do repositório.",
            )
            validation_steps = (
                tr(
                    "Check the repository and organization retention policies.",
                    "Verifique a política padrão de retenção nas configurações do repositório/organização.",
                ),
                tr(
                    "Match `retention-days` to the artifact’s purpose.",
                    "Defina `retention-days` compatível com o uso do artefato.",
                ),
            )

        elif rid == "CCG005":
            expected_impact = tr(
                "Can avoid equivalent checks for the same commit.",
                "Evita disparar duas execuções equivalentes para o mesmo commit em branches com PR.",
            )
            if is_sensitive_pipeline:
                change_risk = "high"
                risk_notes = tr(
                    "Restricting pushes may interrupt deployment or post-merge validation.",
                    "Workflow associado a deploy/environment ou branch protegida; restringir `push` "
                    "sem validar regras de proteção pode impedir validações pós-merge.",
                )
            else:
                change_risk = "moderate"
                risk_notes = tr(
                    "Direct pushes may need checks even without an open pull request.",
                    "Restringir `on.push` pode afetar status checks esperados em pushes diretos "
                    "sem PR aberto ou em regras de Branch Protection.",
                )
            if repo_ctx.is_partial and confidence != "low":
                confidence = "low"
            validation_steps = (
                tr(
                    "Review required checks for pushes and pull requests.",
                    "Confira em Branch Protection Rules quais checks são obrigatórios em `push` vs PR.",
                ),
                tr(
                    "Keep post-merge checks on main and release branches.",
                    "Mantenha `on.push.branches` para `main`/release se houver checks pós-merge.",
                ),
            )

        elif rid == "CCG006":
            expected_impact = tr(
                "Can avoid full test runs for documentation-only changes.",
                "Evita rodar toda a matriz de testes em PRs que alteram apenas documentação ou arquivos inertes.",
            )
            change_risk = "moderate"
            risk_notes = tr(
                "A required workflow skipped by `paths-ignore` can leave the required check pending and block merges.",
                "ATENÇÃO a Required Status Checks: se este workflow for obrigatório na proteção de "
                "branch, usar `paths-ignore` no gatilho fará o PR ficar travado como 'Expected' "
                "quando apenas arquivos ignorados forem alterados.",
            )
            validation_steps = (
                tr(
                    "Check whether branch protection requires this workflow.",
                    "Verifique se o workflow está listado como Required Status Check na branch protegida.",
                ),
                tr(
                    "For required checks, keep the workflow running and gate expensive jobs inside it.",
                    "Se for obrigatório, prefira `dorny/paths-filter` em um job leve de gate em vez de `paths-ignore` no trigger.",
                ),
            )

        elif rid == "CCG007":
            expected_impact = tr(
                "May reduce repeated dependency downloads and builds.",
                "Reduz tempo repetido de download e compilação de dependências entre jobs independentes.",
            )
            change_risk = "safe"
            risk_notes = tr(
                "A weak cache key can restore stale dependencies. Preserve job isolation and parallelism.",
                "Chaves de cache mal definidas podem reutilizar dependências antigas; mantenha "
                "os jobs separados para não perder paralelismo nem isolamento.",
            )
            validation_steps = (
                tr(
                    "Include the lockfile hash in the cache key.",
                    "Vincule a chave de cache ao hash do lockfile (`hashFiles(...)`).",
                ),
                tr(
                    "Check the second run for a cache hit.",
                    "Confirme no log do job que houve cache hit na segunda execução.",
                ),
            )

        return replace(
            finding,
            confidence=confidence,
            change_risk=change_risk,
            risk_notes=risk_notes,
            expected_impact=expected_impact,
            validation_steps=validation_steps,
        )
