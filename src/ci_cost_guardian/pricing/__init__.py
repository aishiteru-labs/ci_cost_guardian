"""Estimativas reproduzíveis, independentes da API de cobrança."""

from decimal import Decimal

from ci_cost_guardian.cost_models import (
    BilledCost,
    CostDivergenceReason,
    CostEvidence,
    CostReconciliation,
    EstimatedCost,
    ObservedUsage,
)
from ci_cost_guardian.i18n import tr

from .catalog import GITHUB_CATALOG, PricingCatalog, Rate, nonnegative

__all__ = ["GITHUB_CATALOG", "CostCalculator", "PricingCatalog", "Rate", "reconcile"]


class CostCalculator:
    def __init__(self, catalog: PricingCatalog = GITHUB_CATALOG):
        self.catalog = catalog

    def estimate(
        self,
        observed: ObservedUsage,
        *,
        allowance_minutes=Decimal(0),
        allowance_usd=Decimal(0),
        credits=Decimal(0),
        public=False,
    ) -> EstimatedCost:
        """Franquia e créditos são saldos explícitos para a janela, aplicados em ordem UTC."""
        nonnegative(allowance_minutes)
        nonnegative(allowance_usd)
        if allowance_minutes and allowance_usd:
            raise ValueError(
                tr("Choose one allowance unit.", "Escolha uma única unidade de franquia.")
            )
        nonnegative(credits)
        remaining = allowance_minutes
        total = Decimal(0)
        minutes = 0
        lines = []
        refs = set()
        ev = observed.evidence
        missing = set(ev.missing_data)
        rows = ev.metadata.get("jobs", ())
        if (
            len(rows) != observed.total_jobs
            or sum(r["minutes"] for r in rows) != observed.total_rounded_minutes
        ):
            missing.add("job_detail")
        for row in sorted(rows, key=lambda r: (r["started_at"], r["job_id"])):
            category = row["category"]
            if category == "self_hosted" or (public and category in ("ubuntu", "macos", "windows")):
                continue
            rate = self.catalog.lookup(row["sku"], row["started_at"])
            if rate is None:
                missing.add("unpriced:" + row["label"])
                continue
            refs.add(rate.source)
            qty = Decimal(row["minutes"])
            minutes += qty
            weight = rate.allowance_multiplier
            free = min(qty, remaining / weight) if weight else Decimal(0)
            remaining = max(Decimal(0), remaining - free * weight)
            amount = (qty - free) * rate.unit_rate * rate.multiplier
            total += amount
            lines.append(
                {
                    "job_id": row["job_id"],
                    "sku": rate.sku,
                    "since": rate.since,
                    "unit_rate": rate.unit_rate,
                    "multiplier": rate.multiplier,
                    "allowance_multiplier": weight,
                    "minutes": qty,
                    "free_minutes": free,
                    "amount": amount,
                }
            )
        included = min(total, allowance_usd)
        credit = min(total - included, credits)
        evidence = CostEvidence(
            "github_list_prices",
            "github",
            observed.period,
            ev.collected_at,
            "per_job_rate_at_start_then_allowance_then_credit",
            "unavailable" if missing else "medium",
            self.catalog.version,
            tuple(sorted(missing)),
            assumptions=(
                tr("Public repository scenario.", "Cenário público.")
                if public
                else tr("Private repository at list prices.", "Cenário privado a preço de lista."),
                tr(
                    "Balances apply to the entire window without automatic resets. Self-hosted runners are excluded.",
                    "Saldos informados para toda a janela. Sem renovação automática. Self-hosted excluído.",
                ),
            ),
            source_refs=tuple(sorted(refs)),
            metadata={
                "repository": observed.repository,
                "public": public,
                "lines": lines,
                "allowance_minutes": allowance_minutes,
                "allowance_used": allowance_minutes - remaining,
                "allowance_usd": allowance_usd,
                "allowance_usd_used": included,
                "credits": credits,
                "credit_used": credit,
                "priced_subtotal": total,
            },
        )
        return EstimatedCost(
            "github",
            "USD",
            None if missing else total - included - credit,
            self.catalog.version,
            "observed_usage_projection",
            evidence,
            estimated_minutes=Decimal(minutes) if not missing else None,
        )


def reconcile(
    observed: ObservedUsage | None, estimated: EstimatedCost | None, billed: BilledCost | None
) -> CostReconciliation:
    reasons = []

    def note(code, description, direction="unknown"):
        reasons.append(CostDivergenceReason(code, description, direction))

    if not observed:
        note(
            "USAGE_UNAVAILABLE",
            tr("Run history unavailable.", "Histórico de execução indisponível."),
        )
    else:
        if observed.parallel_job_runs:
            note(
                "PARALLEL_JOBS",
                tr(
                    "Parallel jobs accumulate minutes separately.",
                    "Jobs simultâneos acumulam minutos individualmente.",
                ),
            )
        if observed.total_job_seconds < observed.total_rounded_minutes * 60:
            note(
                "ROUNDING",
                tr(
                    "Rounding each job up increases projected minutes.",
                    "Frações arredondadas por job aumentam os minutos projetados.",
                ),
            )
        if observed.cancelled_runs or any(r.cancelled_job_count for r in observed.by_runner):
            note(
                "CANCELLED",
                tr(
                    "Time spent before cancellation counts toward usage.",
                    "O tempo executado antes do cancelamento entra no consumo.",
                ),
            )
        if any(not r.is_billable_candidate for r in observed.by_runner):
            note(
                "RUNNERS",
                tr(
                    "Some runners are self-hosted or have no identified rate.",
                    "Há runners próprios ou sem identificação de tarifa.",
                ),
            )
        if observed.evidence.missing_data:
            note(
                "PARTIAL_USAGE",
                tr(
                    "Incomplete history. See missing_data.",
                    "Histórico incompleto. Confira missing_data.",
                ),
            )
    if not estimated or estimated.estimated_amount is None:
        note(
            "ESTIMATE_UNAVAILABLE",
            tr(
                "No complete estimate for this window.", "Sem estimativa integral para esta janela."
            ),
        )
    elif any(
        estimated.evidence.metadata.get(k)
        for k in ("credit_used", "allowance_used", "allowance_usd_used")
    ):
        note(
            "ALLOWANCE",
            tr(
                "The estimate includes the supplied allowance or credit.",
                "A projeção inclui franquia ou crédito informado.",
            ),
        )
    if not billed or billed.status == "unavailable":
        note(
            "BILLING_UNAVAILABLE",
            billed.unavailable_reason
            if billed
            else tr("Billing was not requested.", "Faturamento não solicitado."),
        )
    else:
        if (
            billed.discount_amount
            or billed.credits_applied
            or billed.included_allowance_used_minutes
        ):
            note(
                "DISCOUNTS",
                tr(
                    "The API reports a discount, allowance or credit.",
                    "A API informa desconto, franquia ou crédito.",
                ),
                "decreases_billed",
            )
        if billed.effective_paid_amount is None:
            note(
                "PAYMENT_UNKNOWN",
                tr("Actual payment was not reported.", "Valor efetivamente pago não informado."),
            )
        if billed.status != "available" or billed.net_amount is None:
            note(
                "PARTIAL_BILLING",
                tr("Billing data is incomplete.", "Dados de faturamento incompletos."),
            )
        elif (
            not observed
            or not estimated
            or billed.scope != "repository"
            or billed.evidence.period != observed.period
            or estimated.evidence.period != observed.period
            or billed.evidence.metadata.get("repository") != observed.repository
            or estimated.evidence.metadata.get("repository") != observed.repository
            or billed.currency != estimated.currency
            or not billed.provider == observed.provider == estimated.provider
        ):
            note(
                "SCOPE_MISMATCH",
                tr(
                    "Matching scopes, time windows or currencies could not be confirmed.",
                    "Escopos, períodos ou moedas sem equivalência confirmada.",
                ),
            )
        elif estimated.estimated_amount is not None:
            items = billed.evidence.metadata.get("items", ())
            if items and estimated.estimated_minutes is not None:
                reported = sum((item.quantity for item in items), Decimal(0))
                if reported != estimated.estimated_minutes:
                    note(
                        "MINUTE_DELTA",
                        tr(
                            f"The API reported {reported} min. The estimate used {estimated.estimated_minutes} min before allowances.",
                            f"API registrou {reported} min e a projeção usou {estimated.estimated_minutes} min antes da franquia.",
                        ),
                    )
            lines = estimated.evidence.metadata.get("lines", ())
            gross = sum(
                (line["minutes"] * line["unit_rate"] * line["multiplier"] for line in lines),
                Decimal(0),
            )
            if billed.gross_amount is not None and gross != billed.gross_amount:
                note(
                    "GROSS_DELTA",
                    tr(
                        f"List price {gross} and API gross amount {billed.gross_amount} in {billed.currency}.",
                        f"Bruto de lista {gross} e bruto da API {billed.gross_amount} em {billed.currency}.",
                    ),
                )
            delta = billed.net_amount - estimated.estimated_amount
            if delta:
                note(
                    "NET_DELTA",
                    tr(
                        f"API net minus estimate in {billed.currency} = {delta}.",
                        f"Líquido da API menos projeção em {billed.currency} = {delta}.",
                    ),
                    "increases_billed" if delta > 0 else "decreases_billed",
                )
    sources = [x.evidence for x in (observed, estimated, billed) if x and x.evidence]
    evidence = None
    if sources:
        evidence = CostEvidence(
            "cost_reconciliation",
            sources[0].provider,
            sources[0].period,
            max(s.collected_at for s in sources),
            "compare_repository_period_currency",
            "medium"
            if all((observed, estimated, billed)) and not any(s.missing_data for s in sources)
            else "low",
            estimated.pricing_catalog_version if estimated else None,
            source_refs=tuple(dict.fromkeys(ref for s in sources for ref in s.source_refs)),
        )
    return CostReconciliation(
        estimated,
        observed,
        billed,
        tuple(reasons),
        evidence,
    )
