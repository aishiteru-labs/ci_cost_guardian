"""Risk Analyzer: separa gravidade do desperdício (severity) do risco da mudança (change_risk)."""

from __future__ import annotations

from dataclasses import replace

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
            expected_impact = (
                "Reduz execuções concorrentes obsoletas quando novos commits chegam ao mesmo PR."
            )
            if is_sensitive_pipeline:
                change_risk = "high"
                risk_notes = (
                    "Workflow envolve deploy, environment ou branch/tag protegida. "
                    "Ativar `cancel-in-progress: true` de forma incondicional pode abortar "
                    "deploys em andamento ou deixar infraestrutura em estado parcial."
                )
                validation_steps = (
                    "Restrinja o cancelamento apenas a PRs (`${{ github.event_name == 'pull_request' }}`).",
                    "Confirme que jobs de deploy/environment mantêm `cancel-in-progress: false`.",
                )
            elif finding.category == "config_verifiable" and finding.severity == "high":
                change_risk = "moderate"
                risk_notes = (
                    "Verifique antes se a chave `group` estática foi usada intencionalmente "
                    "para serializar acesso a um ambiente ou recurso compartilhado."
                )
                validation_steps = (
                    "Confirme se PRs distintos devem rodar em paralelo.",
                    "Inclua `${{ github.ref }}` ou `${{ github.event.pull_request.number }}` no `group`.",
                )
            else:
                change_risk = "safe"
                risk_notes = (
                    "Em workflows exclusivos de PR sem deploy, cancelar runs antigos do mesmo PR "
                    "preserva apenas o resultado do commit mais recente."
                )
                validation_steps = (
                    "Verifique se nenhum step do PR publica estado externo persistente.",
                    "Teste abrindo dois commits seguidos em um PR de rascunho.",
                )

        elif rid == "CCG002":
            expected_impact = (
                "Executar jobs agnósticos de SO em runners Linux reduz consumo de multiplicador "
                "de minutos quando não há dependência nativa."
            )
            change_risk = "moderate"
            risk_notes = (
                "Scripts externos, ferramentas de linha de comando, symlinks ou caminhos de arquivo "
                "podem depender silenciosamente de macOS ou Windows."
            )
            validation_steps = (
                "Inspecione scripts chamados pelos steps `run:` em busca de binários específicos de SO.",
                "Valide o job em um PR usando `ubuntu-latest` antes de remover o runner original.",
            )

        elif rid == "CCG003":
            expected_impact = (
                "Limita o impacto de jobs travados antes de atingirem o teto padrão de 360 minutos."
            )
            change_risk = "safe"
            risk_notes = (
                "Definir um `timeout-minutes` muito abaixo da duração normal pode interromper "
                "execuções legítimas em picos de lentidão."
            )
            validation_steps = (
                "Consulte a duração recente do job e defina margem segura (ex.: 2x o tempo típico).",
            )

        elif rid == "CCG004":
            expected_impact = (
                "Evita retenção prolongada desnecessária de artefatos temporários de CI."
            )
            change_risk = "safe"
            risk_notes = (
                "Alguns artefatos (relatórios de auditoria ou builds de release) podem exigir "
                "retenção maior por política do repositório."
            )
            validation_steps = (
                "Verifique a política padrão de retenção nas configurações do repositório/organização.",
                "Defina `retention-days` compatível com o uso do artefato.",
            )

        elif rid == "CCG005":
            expected_impact = (
                "Evita disparar duas execuções equivalentes para o mesmo commit em branches com PR."
            )
            if is_sensitive_pipeline:
                change_risk = "high"
                risk_notes = (
                    "Workflow associado a deploy/environment ou branch protegida; restringir `push` "
                    "sem validar regras de proteção pode impedir validações pós-merge."
                )
            else:
                change_risk = "moderate"
                risk_notes = (
                    "Restringir `on.push` pode afetar status checks esperados em pushes diretos "
                    "sem PR aberto ou em regras de Branch Protection."
                )
            if repo_ctx.is_partial and confidence != "low":
                confidence = "low"
            validation_steps = (
                "Confira em Branch Protection Rules quais checks são obrigatórios em `push` vs PR.",
                "Mantenha `on.push.branches` para `main`/release se houver checks pós-merge.",
            )

        elif rid == "CCG006":
            expected_impact = (
                "Evita rodar toda a matriz de testes em PRs que alteram apenas documentação ou arquivos inertes."
            )
            change_risk = "moderate"
            risk_notes = (
                "ATENÇÃO a Required Status Checks: se este workflow for obrigatório na proteção de "
                "branch, usar `paths-ignore` no gatilho fará o PR ficar travado como 'Expected' "
                "quando apenas arquivos ignorados forem alterados."
            )
            validation_steps = (
                "Verifique se o workflow está listado como Required Status Check na branch protegida.",
                "Se for obrigatório, prefira `dorny/paths-filter` em um job leve de gate em vez de `paths-ignore` no trigger.",
            )

        elif rid == "CCG007":
            expected_impact = (
                "Reduz tempo repetido de download e compilação de dependências entre jobs independentes."
            )
            change_risk = "safe"
            risk_notes = (
                "Chaves de cache mal definidas podem reutilizar dependências antigas; mantenha "
                "os jobs separados para não perder paralelismo nem isolamento."
            )
            validation_steps = (
                "Vincule a chave de cache ao hash do lockfile (`hashFiles(...)`).",
                "Confirme no log do job que houve cache hit na segunda execução.",
            )

        return replace(
            finding,
            confidence=confidence,
            change_risk=change_risk,
            risk_notes=risk_notes,
            expected_impact=expected_impact,
            validation_steps=validation_steps,
        )
