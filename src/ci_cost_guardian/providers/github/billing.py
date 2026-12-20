"""Collect Actions usage rows. Keep legacy compute totals restricted to direct minutes."""

from datetime import datetime, timedelta
from decimal import Decimal

from ci_cost_guardian.i18n import tr

from ...cost_models import BilledCost, CostEvidence
from ..base import (
    BillingFetchResult,
    ProviderError,
    ProviderPermissionError,
    ProviderRateLimitError,
    RawBillingUsageItem,
)
from .client import Collection

_PATH = {"user": "users", "enterprise": "enterprises", "organization": "organizations"}


def _number(value):
    if value is None:
        return None
    if isinstance(value, (bool, float)):
        raise TypeError
    n = Decimal(value)
    if not n.is_finite() or n < 0 or abs(n.adjusted()) > 18:
        raise ValueError
    return n


def _item(row):
    if (
        row.get("currency", "USD") != "USD"
        or not isinstance(row.get("unitType"), str)
        or not row.get("unitType")
    ):
        raise ValueError
    qty = _number(row["quantity"])
    if qty is None or not isinstance(row["sku"], str) or not row["sku"]:
        raise ValueError
    repo = row.get("repositoryName")
    if row.get("organizationName") is not None and not isinstance(row["organizationName"], str):
        raise TypeError
    if repo is not None and not isinstance(repo, str):
        raise ValueError
    return RawBillingUsageItem(
        row["date"],
        row["product"],
        row["sku"],
        qty,
        row["unitType"],
        _number(row.get("pricePerUnit")),
        _number(row.get("grossAmount")),
        _number(row.get("discountAmount")),
        _number(row.get("netAmount")),
        row.get("organizationName"),
        repo,
    )


def fetch_billing(client, scope, account, period):
    if scope not in _PATH:
        raise ValueError(tr("Invalid billing scope.", "Escopo de cobrança inválido."))
    path = f"/{_PATH[scope]}/{account}/settings/billing/usage"
    c = Collection(client)
    items = []
    seen = set()
    reason = None
    access_denied = False
    start = period.start
    end = period.end
    if start.time() != datetime.min.time() or end.time() != datetime.min.time():
        return BillingFetchResult(
            "unavailable",
            scope,
            (),
            c.metadata(),
            tr("Billing requires full UTC days.", "Billing requer dias UTC completos."),
        )
    day = start.date()
    try:
        while day < end.date():
            # A API aceita mês ou dia. As consultas mensais são disjuntas.
            next_month = (
                end.date()
                if (day.year, day.month) == (end.year, end.month)
                else (day.replace(day=28) + timedelta(days=4)).replace(day=1)
            )
            for row in c.rows(path, "usageItems", 10, year=day.year, month=day.month):
                try:
                    if row["product"].casefold() != "actions":
                        continue
                    date = datetime.fromisoformat(row["date"]).date()
                    if not day <= date < min(next_month, end.date()):
                        continue
                    item = _item(row)
                    if item in seen:
                        c.truncated = True
                        reason = tr(
                            "Identical items without IDs make the total ambiguous.",
                            "Itens idênticos sem ID. Total ambíguo.",
                        )
                        continue
                    seen.add(item)
                    items.append(item)
                except (KeyError, ValueError, TypeError, AttributeError, ArithmeticError):
                    c.truncated = True
            day = next_month
    except ProviderError as exc:
        c.truncated = True
        access_denied = isinstance(exc, ProviderPermissionError)
        reason = str(exc)
        if isinstance(exc, ProviderRateLimitError):
            reason += tr(
                f" Wait {exc.retry_after_seconds} s.", f" Aguarde {exc.retry_after_seconds} s."
            )
    if c.truncated:
        reason = reason or tr(
            "Partial collection or invalid billing item.",
            "Coleta parcial ou item de cobrança inválido.",
        )
    status = ("partial" if items else "unavailable") if c.truncated else "available"
    return BillingFetchResult(status, scope, items, c.metadata(), reason, access_denied)


def repository_billing(result, repository, period):
    """Nunca distribui totais da conta nem reconstrói valores ausentes."""
    rows = []
    ambiguous = False
    owner, repo = repository.casefold().split("/")
    for item in result.items:
        if item.product.casefold() != "actions" or item.unit_type.casefold() not in {
            "minute",
            "minutes",
        }:
            continue
        label = (item.repository_name or "").casefold()
        org = (item.organization_name or "").casefold()
        if org and org != owner:
            if label == repository.casefold():
                ambiguous = True
            continue
        if label == repository.casefold() or (
            label == repo and (org == owner or (not org and result.scope == "user"))
        ):
            rows.append(item)
        elif not label or (label == repo and not org):
            ambiguous = True
    missing = []
    if ambiguous:
        missing.append("ambiguous_repository")
    if result.status != "available":
        missing.append(result.unavailable_reason or "billing_incomplete")
    if not rows:
        missing.append("no_repository_items")

    def total(field):
        amounts = [getattr(item, field) for item in rows]
        if not amounts or None in amounts:
            missing.append(field)
            return None
        return sum(amounts, Decimal(0))

    gross, discount, net = (total(k) for k in ("gross_amount", "discount_amount", "net_amount"))
    status = "available" if not missing else "partial" if rows else "unavailable"
    evidence = CostEvidence(
        "github_billing_usage",
        "github",
        period,
        result.metadata.collected_at,
        "sum_direct_actions_minutes_by_repository",
        "high" if not missing else "low" if rows else "unavailable",
        missing_data=missing,
        source_refs=result.metadata.endpoints_called,
        limitations=(
            tr(
                "Actions compute only. Partial values are subtotals.",
                "Somente computação Actions. Valores parciais são subtotais. Pagamento não informado.",
            ),
        ),
        metadata={"repository": repository, "scope": result.scope, "items": rows},
    )
    return BilledCost(
        "github",
        "repository",
        status,
        gross_amount=gross,
        discount_amount=discount,
        net_amount=net,
        unavailable_reason=(
            result.unavailable_reason or tr("No attributable items.", "Nenhum item atribuível.")
        )
        if not rows
        else None,
        evidence=evidence,
    )
