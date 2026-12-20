"""Project measured job minutes and window estimates without extrapolating invoices."""

from collections import defaultdict
from dataclasses import dataclass
from decimal import MAX_EMAX, MIN_EMIN, Decimal, localcontext
from typing import Literal

from ci_cost_guardian.analyzers.usage import classify_runner
from ci_cost_guardian.cost_models import (
    BillingStatus,
    CostReconciliation,
    ObservedUsage,
    validate_decimal,
)
from ci_cost_guardian.i18n import tr
from ci_cost_guardian.reporter import _CONTROLS, _Terminal, _to_json_compatible, _width, _wrap

RunnerProjection = tuple[str, Decimal, Decimal, Decimal]
_LOW = Decimal("0.8")
_HIGH = Decimal("1.25")
BudgetMetric = Literal[
    "projected_minutes_baseline",
    "estimated_amount_baseline",
    "observed_minutes",
    "billed_amount",
    "storage_amount",
    "total_amount",
]
BudgetStatus = Literal["pass", "warn", "fail", "unavailable"]


@dataclass(frozen=True, slots=True)
class BudgetCheck:
    metric: BudgetMetric
    actual: Decimal | None
    limit: Decimal
    status: BudgetStatus
    ratio_pct: Decimal | None
    message: str
    gate: str = "warn"
    confidence: str = "low"
    window: str = "30d"
    notes: str = ""
    source: str = "forecast"
    data_status: str = "ESTIMATED"


@dataclass(frozen=True, slots=True)
class CostForecast:
    """Linear scenarios. A missing measurement or estimate stays unknown."""

    window_days: int
    horizon_days: int
    scale_factor: Decimal
    observed_minutes: Decimal | None
    projected_minutes_low: Decimal | None
    projected_minutes_baseline: Decimal | None
    projected_minutes_high: Decimal | None
    estimated_amount_low: Decimal | None
    estimated_amount_baseline: Decimal | None
    estimated_amount_high: Decimal | None
    by_runner: tuple[RunnerProjection, ...]
    billing_status: BillingStatus
    calibration_error_pct: Decimal | None
    warnings: tuple[str, ...]
    currency: str | None = None
    model: str = "linear"


def _metric_label(metric: BudgetMetric) -> str:
    return {
        "projected_minutes_baseline": tr("Projected minutes", "Minutos projetados"),
        "estimated_amount_baseline": tr("Estimated USD", "Estimativa em USD"),
        "billed_amount": tr("Billed compute USD", "Computação USD"),
        "storage_amount": tr("Storage USD", "Armazenamento USD"),
        "total_amount": tr("Total Actions USD", "Total Actions USD"),
        "observed_minutes": tr("Observed minutes", "Minutos observados"),
    }[metric]


def validate_budget(
    max_minutes: Decimal | None, max_usd: Decimal | None, warn_pct: Decimal
) -> None:
    """Share validation between Python callers and the pre-network CLI check."""
    validate_decimal(max_minutes, "--max-projected-minutes")
    validate_decimal(max_usd, "--max-projected-usd")
    validate_decimal(warn_pct, "--budget-warn-pct")
    if warn_pct is None or not 1 <= warn_pct <= 100:
        raise ValueError(
            tr("--budget-warn-pct must be 1–100.", "--budget-warn-pct deve estar entre 1 e 100.")
        )


def evaluate_budget(
    forecast: CostForecast,
    *,
    max_minutes: Decimal | None = None,
    max_usd: Decimal | None = None,
    warn_pct: Decimal = Decimal(80),
    limits=None,
    evidence=None,
    gate="warn",
) -> tuple[BudgetCheck, ...]:
    """Evaluate baseline projections only, without changing the forecast or its inputs."""
    validate_budget(max_minutes, max_usd, warn_pct)
    checks = []
    evidence = evidence or {}
    if gate not in ("warn", "fail"):
        raise ValueError("Invalid gate")
    pairs = [
        ("projected_minutes_baseline", forecast.projected_minutes_baseline, max_minutes),
        (
            "estimated_amount_baseline",
            forecast.estimated_amount_baseline if forecast.currency == "USD" else None,
            max_usd,
        ),
    ]
    for metric, limit in (limits or {}).items():
        validate_decimal(limit, "limit")
        if metric == "observed_minutes":
            actual = (
                forecast.observed_minutes
                if evidence.get("usage_status", "OBSERVED") == "OBSERVED"
                else None
            )
        elif metric in ("billed_amount", "storage_amount", "total_amount"):
            actual = (
                evidence.get(metric)
                if evidence.get("currency") == "USD" and evidence.get("billing_status") == "BILLED"
                else None
            )
        else:
            raise ValueError("Invalid budget metric")
        pairs.append((metric, actual, limit))
    for metric, actual, limit in pairs:
        validate_decimal(actual, "actual")
        if limit is None:
            continue
        ratio = None
        if actual is not None and limit:
            # Preserve close boundaries even for inputs longer than the default precision.
            with localcontext() as ctx:
                ctx.Emax, ctx.Emin = MAX_EMAX, MIN_EMIN
                ctx.prec = max(
                    ctx.prec, sum(len(v.as_tuple().digits) for v in (actual, limit, warn_pct)) + 3
                )
                ratio = actual / limit * 100
        status: BudgetStatus
        if actual is None:
            status = "unavailable"
            detail = tr("unavailable, limit not evaluated", "indisponível, limite não avaliado")
        elif actual > limit:
            status = "fail"
            detail = tr("limit exceeded", "limite excedido")
        elif ratio is not None and ratio >= warn_pct:
            status = "warn"
            detail = tr("warning threshold reached", "faixa de alerta atingida")
        else:
            # A zero limit allows only a measured zero. Its percentage stays undefined.
            status = "pass"
            detail = tr("within budget", "dentro do orçamento")
        projected = metric.endswith("_baseline")
        source = (
            "forecast"
            if projected
            else "github_actions_jobs"
            if metric == "observed_minutes"
            else "github_billing_usage"
        )
        state = (
            "ESTIMATED"
            if projected
            else evidence.get("usage_status", "OBSERVED")
            if metric == "observed_minutes"
            else evidence.get("billing_status", "UNAVAILABLE")
        )
        if actual is None and state not in ("PARTIAL", "STALE"):
            state = "UNAVAILABLE"
        checks.append(
            BudgetCheck(
                metric,
                actual,
                limit,
                status,
                ratio,
                f"{_metric_label(metric)}: {detail}.",
                gate,
                evidence.get("confidence", "low")
                if projected
                else "high"
                if actual is not None
                else "low",
                f"{forecast.horizon_days if projected else forecast.window_days}d",
                detail,
                source,
                state,
            )
        )
    return tuple(checks)


def _runner_rows(
    usage: ObservedUsage, window: Decimal, horizon: Decimal
) -> tuple[RunnerProjection, ...]:
    """Group labels by catalog SKU, including measured minutes with no list price."""
    totals: dict[str, Decimal] = defaultdict(Decimal)
    jobs = usage.evidence.metadata.get("jobs", ())
    if jobs:
        for job in jobs:
            totals[job.get("sku") or job.get("category", "unknown")] += Decimal(job["minutes"])
    else:
        for runner in usage.by_runner:
            _, _, sku = classify_runner((runner.runner_label,))
            totals[sku or runner.runner_category] += Decimal(runner.rounded_billable_minutes)

    total = Decimal(usage.total_rounded_minutes)
    if not total:
        return ()
    remaining = total - sum(totals.values(), Decimal(0))
    if remaining < 0:
        return ()
    if remaining:
        totals["unknown"] += remaining

    # Round cumulative shares so the displayed percentages add up to exactly 100.
    rows = []
    cumulative = previous = Decimal(0)
    for sku, minutes in sorted(totals.items(), key=lambda pair: (-pair[1], pair[0])):
        cumulative += minutes
        percentage = (cumulative * 100 / total).quantize(Decimal("0.01"))
        rows.append((sku, minutes, minutes * horizon / window, percentage - previous))
        previous = percentage
    return tuple(rows)


def _calibration(costs: CostReconciliation) -> Decimal | None:
    """Compare the same window's priced subtotal with gross billing, before USD credits."""
    bill, estimate = costs.billed, costs.estimated
    if (
        bill is None
        or bill.status != "available"
        or bill.gross_amount is None
        or bill.gross_amount <= 0
        or estimate is None
        or estimate.estimated_amount is None
        or bill.currency != estimate.currency
        or bill.provider != estimate.provider
        or bill.scope != "repository"
        or bill.evidence is None
        or bill.evidence.period != estimate.evidence.period
        or any(reason.code == "SCOPE_MISMATCH" for reason in costs.divergences)
    ):
        return None
    subtotal = estimate.evidence.metadata.get("priced_subtotal")
    if not isinstance(subtotal, Decimal) or not subtotal.is_finite() or subtotal < 0:
        return None
    return (subtotal - bill.gross_amount) / bill.gross_amount * 100


def build_forecast(
    costs: CostReconciliation,
    window_days: int,
    horizon_days: int = 30,
    *,
    auth_source: str | None = None,
    billing_denied: bool = False,
    billing_disabled: bool = False,
) -> CostForecast:
    """Scale the supplied window to a fixed horizon. Billing is diagnostic only."""
    for name, days in (("window_days", window_days), ("horizon_days", horizon_days)):
        if type(days) is not int or days < 1:
            raise ValueError(
                tr(f"{name} must be a positive integer.", f"{name} deve ser inteiro positivo.")
            )

    window, horizon = Decimal(window_days), Decimal(horizon_days)
    usage, estimate, bill = costs.observed, costs.estimated, costs.billed
    status = bill.status if bill else "unavailable"
    warnings = []
    if window_days < 14:
        warnings.append(
            tr(
                "Short window (under 14 days). Weekly patterns may be underrepresented.",
                "Janela curta (menos de 14 dias). O padrão semanal pode estar pouco representado.",
            )
        )
    minutes = Decimal(usage.total_rounded_minutes) if usage else None
    runners = _runner_rows(usage, window, horizon) if usage else ()
    if usage is None:
        warnings.append(
            tr("Usage unavailable. No projection.", "Consumo indisponível. Sem projeção.")
        )
    elif usage.evidence.missing_data:
        warnings.append(
            tr(
                "Partial usage. Missing jobs can lower the projection.",
                "Consumo parcial. Jobs ausentes podem reduzir a projeção.",
            )
        )
    if minutes and not runners:
        warnings.append(
            tr(
                "Runner totals conflict with observed minutes.",
                "Totais por runner incompatíveis com os minutos observados.",
            )
        )
    if estimate and any(key.startswith("unpriced:") for key in estimate.evidence.missing_data):
        warnings.append(
            tr(
                "Unpriced runners. Cost projection unavailable.",
                "Há runners sem tarifa. Projeção de custo indisponível.",
            )
        )
    if estimate and any(
        estimate.evidence.metadata.get(key)
        for key in ("allowance_used", "allowance_usd_used", "credit_used")
    ):
        warnings.append(
            tr(
                "The estimate scales window allowances and credits proportionally. Resets are not modeled.",
                "A estimativa escala franquias e créditos da janela proporcionalmente, sem simular renovações.",
            )
        )
    error = _calibration(costs) if usage else None
    if auth_source == "unauthenticated":
        warnings.append(
            tr(
                "Anonymous public access is limited to 60 requests/hour. Set GITHUB_TOKEN or run gh auth login for private repositories and Billing.",
                "O acesso anônimo a dados públicos tem limite de 60 requisições/hora. Use GITHUB_TOKEN ou gh auth login para repositórios privados e faturamento.",
            )
        )
    if billing_denied:
        warnings.append(
            tr(
                "Billing read access unavailable for this token and owner. No calibration.",
                "Token sem permissão de leitura do faturamento deste proprietário. Sem calibração.",
            )
        )
    elif billing_disabled:
        warnings.append(
            tr("Billing disabled. No calibration.", "Faturamento desativado. Sem calibração.")
        )
    elif status == "unavailable":
        warnings.append(
            tr("Billing unavailable. No calibration.", "Faturamento indisponível. Sem calibração.")
        )
    elif status == "partial":
        warnings.append(
            tr("Partial billing. No calibration.", "Faturamento parcial. Sem calibração.")
        )
    elif error is None:
        warnings.append(
            tr(
                "Calibration requires a comparable priced subtotal and positive gross billing.",
                "A calibração exige subtotal comparável e faturamento bruto positivo.",
            )
        )

    # Multiply before dividing to avoid rounding a recurring scale factor twice.
    baseline = minutes * horizon / window if minutes is not None else None
    amount = estimate.estimated_amount if usage and estimate else None
    projected = amount * horizon / window if amount is not None else None
    return CostForecast(
        window_days=window_days,
        horizon_days=horizon_days,
        scale_factor=horizon / window,
        observed_minutes=minutes,
        projected_minutes_low=baseline * _LOW if baseline is not None else None,
        projected_minutes_baseline=baseline,
        projected_minutes_high=baseline * _HIGH if baseline is not None else None,
        estimated_amount_low=projected * _LOW if projected is not None else None,
        estimated_amount_baseline=projected,
        estimated_amount_high=projected * _HIGH if projected is not None else None,
        by_runner=runners,
        billing_status=status,
        calibration_error_pct=error,
        warnings=tuple(warnings),
        currency=estimate.currency if estimate else None,
    )


def forecast_to_dict(
    forecast: CostForecast,
    budget_checks: tuple[BudgetCheck, ...] = (),
) -> dict[str, object]:
    """Use the v2 decimal-string convention and include named fields for each SKU."""
    payload = _to_json_compatible(forecast)
    keys = ("sku", "observed_minutes", "projected_minutes_baseline", "share_pct")
    payload["by_runner"] = [dict(zip(keys, row, strict=True)) for row in payload["by_runner"]]
    if budget_checks:
        payload["budget_checks"] = _to_json_compatible(budget_checks)
    return payload


def _table(term: _Terminal, rows: list[tuple[str, ...]]) -> list[str]:
    """Right-align numeric columns. Stack labeled values when a row would overflow."""
    clean = [tuple(cell.translate(_CONTROLS).expandtabs(4) for cell in row) for row in rows]
    widths = [max(map(_width, column)) for column in zip(*clean, strict=True)]
    lines = []
    if sum(widths) + 2 * (len(widths) - 1) > term.width:
        for row in clean[1:]:
            lines.extend(term.flow(row[0], "path"))
            for label, value in zip(clean[0][1:], row[1:], strict=True):
                lines.extend(term.flow(f"{label}  {value}", prefix="  "))
        return lines
    for i, row in enumerate(clean):
        cells = []
        for j, cell in enumerate(row):
            pad = " " * (widths[j] - _width(cell))
            value = cell + pad if j == 0 else pad + cell
            tone = "muted" if i == 0 else "path" if j == 0 or "█" in cell else ""
            cells.append(term.paint(value, tone))
        lines.append("  ".join(cells))
    return lines


def _runner_bar(share: Decimal) -> str:
    filled = max(0, min(20, int((share * 20 / 100).to_integral_value())))
    return "█" * filled + "░" * (20 - filled)


def _budget_values(check: BudgetCheck) -> str:
    actual = str(check.actual) if check.actual is not None else "—"
    pct = check.ratio_pct
    ratio = ""
    if pct is not None:
        ratio = f" ({pct:.2E}%)" if pct.adjusted() > 9 else f" ({pct:.2f}%)"
    return f"{actual} / {check.limit}{ratio}"


def format_forecast_summary(forecast: CostForecast, checks: tuple[BudgetCheck, ...]) -> str:
    """Markdown for the composite Action. Only emit known labels and numeric data."""
    missing = tr("unavailable", "indisponível")
    minutes = forecast.projected_minutes_baseline
    usd = forecast.estimated_amount_baseline if forecast.currency == "USD" else None
    lines = [
        f"### CI Cost Guardian · {forecast.horizon_days} " + tr("days", "dias"),
        "",
        tr("Baseline", "Cenário base")
        + " · "
        + (f"{minutes:.2f} min" if minutes is not None else f"min: {missing}")
        + " · "
        + (f"USD {usd:.4f}" if usd is not None else f"USD: {missing}"),
    ]
    if checks:
        lines.extend(
            ["", tr("**Budget · projected / limit**", "**Orçamento · projeção / limite**"), ""]
        )
        for check in checks:
            lines.append(
                f"- **{check.status.upper()}** · {_metric_label(check.metric)} · {_budget_values(check)}"
            )
    if forecast.warnings:
        lines.extend(
            ["", tr("See report for forecast caveats.", "Consulte as ressalvas no relatório.")]
        )
    return "\n".join(lines) + "\n\n"


def format_forecast_text(
    forecast: CostForecast,
    no_color: bool = False,
    *,
    budget_checks: tuple[BudgetCheck, ...] = (),
) -> str:
    """Render scenarios and historical calibration in the current CLI language."""
    term = _Terminal(no_color)
    f = forecast
    missing = tr("unavailable", "indisponível")
    title = tr(
        f"Forecast | {f.window_days} days (UTC) → {f.horizon_days} days",
        f"Previsão | {f.window_days} dias (UTC) → {f.horizon_days} dias",
    )
    lines = term.flow(title, "gold")
    observed = f"{f.observed_minutes} min" if f.observed_minutes is not None else missing
    lines.extend(term.flow(tr("Observed  ", "Observado  ") + observed))
    lines.extend(
        term.flow(
            tr(
                "Weekday scenarios. No confidence intervals."
                if f.model == "weekday"
                else "Linear scenarios based on observed pace. No confidence intervals.",
                "Cenários por dia da semana. Sem intervalos de confiança."
                if f.model == "weekday"
                else "Cenários lineares pelo ritmo observado. Sem intervalos de confiança.",
            ),
            "muted",
        )
    )

    labels = (
        tr("Scenario", "Cenário"),
        tr("Low (80%)", "Baixo (80%)"),
        tr("Baseline (100%)", "Base (100%)"),
        tr("High (125%)", "Alto (125%)"),
    )
    minutes = (f.projected_minutes_low, f.projected_minutes_baseline, f.projected_minutes_high)
    costs = (f.estimated_amount_low, f.estimated_amount_baseline, f.estimated_amount_high)
    money = tr("Estimate", "Estimativa") + (f" ({f.currency})" if f.currency else "")
    durations = [f"{m:.2f}" if m is not None else missing for m in minutes]
    prices = [f"{a:.4f}" if a is not None and f.currency else missing for a in costs]
    lines.append("")
    lines.extend(_table(term, [labels, (tr("Minutes", "Minutos"), *durations), (money, *prices)]))

    lines.append("")
    lines.append(
        term.paint(tr("Runners · baseline minutes", "Runners · minutos no cenário base"), "gold")
    )
    if f.by_runner:
        header = (
            "SKU",
            tr("Observed", "Observado"),
            tr("Projected", "Projetado"),
            "%",
            tr("Minute share", "Parcela dos minutos"),
        )
        runners = [
            (sku, str(obs), f"{projected:.2f}", f"{pct:.2f}%", _runner_bar(pct))
            for sku, obs, projected, pct in f.by_runner
        ]
        lines.extend(_table(term, [header, *runners]))
    else:
        lines.append(
            term.paint(tr("No runner breakdown.", "Sem detalhamento por runner."), "muted")
        )

    status, tone = {
        "available": (tr("AVAILABLE", "DISPONÍVEL"), "safe"),
        "partial": (tr("PARTIAL", "PARCIAL"), "medium"),
        "unavailable": (missing.upper(), "info"),
    }[f.billing_status]
    lines.extend(["", tr("Billing  ", "Faturamento  ") + term.paint(f"[{status}]", tone)])
    error = f.calibration_error_pct
    calibration = (
        missing
        if error is None
        else f"{error:+.2f}% "
        + tr("(window subtotal vs. gross billing)", "(subtotal da janela vs. bruto faturado)")
    )
    lines.extend(term.flow(tr("Calibration error  ", "Erro de calibração  ") + calibration))
    if budget_checks:
        tones = {"pass": "safe", "warn": "medium", "fail": "high", "unavailable": "medium"}
        lines.extend(
            [
                "",
                term.paint(
                    tr("Budget · projected / limit", "Orçamento · projeção / limite"), "gold"
                ),
            ]
        )
        for check in budget_checks:
            badge = f"[{check.status.upper()}]"
            label = _metric_label(check.metric)
            text = f"{label:<19}  {_budget_values(check)}"
            for i, part in enumerate(_wrap(text, term.width - 15)):
                prefix = term.paint(badge.ljust(15), tones[check.status]) if i == 0 else " " * 15
                lines.append(prefix + term.paint(part))
    if f.warnings:
        lines.extend(["", term.paint(tr("Warnings", "Avisos"), "medium")])
        for warning in f.warnings:
            for i, part in enumerate(_wrap(warning, term.width - 2)):
                lines.append(term.paint("• " if i == 0 else "  ", "medium") + term.paint(part))
    return "\n".join(lines)
