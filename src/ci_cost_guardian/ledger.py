"""Attribute official rows, build comparable daily observations and save explicit local snapshots."""

import json
import os
import secrets
import time
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

from .i18n import tr
from .reconciliation import backtest, compare, seasonal
from .redaction import redact
from .reporter import _to_json_compatible
from .safe_files import directory, read, relative, workspace, write

HISTORY = ".ci-cost-guardian/history"
MAX_BYTES = 16 * 1024 * 1024


def line_items(result, repo, account, period):
    """Store only directly attributed Actions rows, never other repositories' charges."""
    if result is None:
        return [], False
    owner, short = repo.casefold().split("/")
    records = []
    ambiguous = False
    for item in result.items:
        if item.product.casefold() != "actions":
            continue
        label = (item.repository_name or "").casefold()
        org = (item.organization_name or "").casefold()
        if org and org != owner:
            ambiguous |= label == repo.casefold()
            continue
        if not (
            label == repo.casefold()
            or (label == short and (org == owner or result.scope == "user"))
        ):
            ambiguous |= not label or label == short
            continue
        day = datetime.fromisoformat(item.date).date().isoformat()
        if not period.start.date().isoformat() <= day < period.end.date().isoformat():
            continue
        kind = "compute" if item.unit_type.casefold() in ("minute", "minutes") else "other"
        if kind == "other":
            sku = item.sku.casefold()
            if "cache" in sku:
                kind = "cache"
            elif "artifact" in sku:
                kind = "artifacts"
            elif "storage" in sku or "gb" in item.unit_type.casefold():
                kind = "storage"
        complete = result.status == "available" and None not in (
            item.net_amount,
            item.gross_amount,
            item.discount_amount,
        )
        records.append(
            {
                "account": account or owner,
                "organization": item.organization_name,
                "repository": repo,
                "billing_period": day[:7],
                "date": day,
                "product": item.product,
                "sku": item.sku,
                "unit_type": item.unit_type,
                "quantity": item.quantity,
                "price_per_unit": item.price_per_unit,
                "gross_amount": item.gross_amount,
                "discount_amount": item.discount_amount,
                "net_amount": item.net_amount,
                "collected_at": result.metadata.collected_at,
                "source": "github_billing_usage",
                "permissions": "billing:read" if not result.access_denied else "denied",
                "scope": result.scope,
                "kind": kind,
                "data_status": "BILLED" if complete else "PARTIAL",
            }
        )
    return records, ambiguous


def _sum(items, kinds=None, field="net_amount"):
    rows = [r for r in items if kinds is None or r["kind"] in kinds]
    if not rows or any(r[field] is None or r["data_status"] != "BILLED" for r in rows):
        return None
    return sum((r[field] for r in rows), D(0))


STORAGE = {"storage", "cache", "artifacts"}


def _daily(costs, period, items):
    usage, estimate = costs.observed, costs.estimated
    measured = bool(usage and not usage.evidence.missing_data)
    priced = bool(measured and estimate and estimate.estimated_amount is not None)
    if (period.end - period.start).days > 3660 or (not usage and not items):
        return []
    if period.start.time() != datetime.min.time() or period.end.time() != datetime.min.time():
        return []
    meta = estimate.evidence.metadata if estimate else {}
    jobs = defaultdict(list)
    for j in usage.evidence.metadata.get("jobs", ()) if usage else ():
        jobs[j["started_at"].date()].append(j)
    bills = defaultdict(list)
    for row in items:
        bills[row["date"]].append(row)
    prices = {line["job_id"]: line["amount"] for line in meta.get("lines", ())}
    remaining = meta.get("allowance_usd", D(0)) + meta.get("credits", D(0))
    balances = bool(remaining or meta.get("allowance_minutes"))
    rows = []
    for n in range((period.end - period.start).days):
        day = period.start.date() + timedelta(days=n)
        records = jobs[day]
        by_runner = defaultdict(lambda: D(0))
        for job in records:
            by_runner[job["sku"] or job["category"]] += D(job["minutes"])
        amount = sum((prices.get(j["job_id"], D(0)) for j in records), D(0))
        applied = min(remaining, amount)
        remaining -= applied
        charged = bills[day.isoformat()]
        rows.append(
            {
                "date": day.isoformat(),
                "minutes": sum(by_runner.values(), D(0)) if measured else None,
                "by_runner": dict(by_runner),
                "failed_minutes": sum((D(j["minutes"]) for j in records if j.get("failed")), D(0)),
                "retry_minutes": sum((D(j["minutes"]) for j in records if j["attempt"] > 1), D(0)),
                "balances": balances,
                "estimate": amount - applied if priced else None,
                "gross": _sum(charged, {"compute"}, "gross_amount"),
                "net_amount": _sum(charged, {"compute"}),
                "storage": _sum(charged, STORAGE),
                "cache": _sum(charged, {"cache"}),
                "artifacts": _sum(charged, {"artifacts"}),
            }
        )
    return rows


def snapshot(args, costs, forecast=None):
    """Build an evidence bundle independent of terminal language and credentials."""
    bill, obs, est = costs.billed, costs.observed, costs.estimated
    period = args.period
    result = getattr(args, "billing_result", None)
    items, ambiguous = line_items(result, args.repo, args.billing_account, period)
    state = "UNAVAILABLE"
    if result and (items or result.status == "partial"):
        state = (
            "BILLED"
            if result.status == "available"
            and not ambiguous
            and items
            and all(r["data_status"] == "BILLED" for r in items)
            else "PARTIAL"
        )
    elif bill and bill.status == "available":
        state = "BILLED"
    elif bill and bill.status == "partial":
        state = "PARTIAL"
    if state != "BILLED":
        for item in items:
            item["data_status"] = "PARTIAL"
    usage_state = (
        "UNAVAILABLE" if not obs else "PARTIAL" if obs.evidence.missing_data else "OBSERVED"
    )
    amount = est.estimated_amount if est else None
    actual = bill.net_amount if bill and bill.status == "available" else None
    currency = est.currency if est else bill.currency if bill else "USD"
    unit = bill.currency if bill else currency
    daily = _daily(costs, period, items)
    same = unit == currency and not any(d.code == "SCOPE_MISMATCH" for d in costs.divergences)
    if not same:
        state = "PARTIAL"
        actual = None
        for item in items:
            item["data_status"] = "PARTIAL"
        daily = []
    score = backtest(
        daily,
        state == "BILLED"
        and usage_state == "OBSERVED"
        and all(r["net_amount"] is not None for r in daily),
    )
    if amount is None:
        score["uncertainties"].append("missing_estimate")
    if daily and any(r["net_amount"] is None for r in daily):
        score["uncertainties"].append("missing_daily_billing")
    now = (
        result.metadata.collected_at
        if result
        else obs.evidence.collected_at
        if obs
        else datetime.now(UTC)
    )
    if (result is not None and result.access_denied) or getattr(args, "billing_denied", False):
        score["uncertainties"].append("billing_permission")
    first = max(period.end.date(), now.date() + timedelta(days=1))
    projected = seasonal(daily, first)
    baseline = forecast.estimated_amount_baseline if forecast else None
    selected = projected.get("projected_compute") if forecast and len(daily) >= 21 else None
    current = compare(amount, actual, currency=currency, actual_currency=unit, status=state)
    return dict(
        permissions="denied"
        if "billing_permission" in score["uncertainties"]
        else "billing:read"
        if items
        else "unknown",
        schema=4,
        repository=args.repo,
        window_start=period.start.isoformat(),
        window_end=period.end.isoformat(),
        collected_at=now.isoformat(),
        currency=currency,
        usage_status=usage_state,
        billing_status=state,
        estimate_status="ESTIMATED" if amount is not None else "UNAVAILABLE",
        observed_minutes=D(obs.total_rounded_minutes) if obs else None,
        observed_cost=None,
        estimated_amount=amount,
        billed_amount=actual,
        gross_amount=bill.gross_amount if bill else None,
        discount_amount=bill.discount_amount if bill else None,
        effective_paid_amount=bill.effective_paid_amount if bill else None,
        storage_amount=_sum(items, STORAGE),
        total_amount=_sum(items),
        potential_savings=None,
        source={
            "observed": "github_actions_jobs",
            "estimated": est.pricing_catalog_version if est else None,
            "billed": "github_billing_usage" if result else None,
            "forecast": "weekday"
            if selected is not None
            else "linear"
            if baseline is not None
            else None,
        },
        forecast_start=first.isoformat(),
        forecast_end=(first + timedelta(days=30)).isoformat(),
        prediction=selected if selected is not None else baseline,
        seasonal=projected,
        reconciliation=current,
        daily=daily,
        items=items,
        **score,
    )


def _parse(raw):
    def invalid(_):
        raise ValueError("Invalid snapshot number")

    data = json.loads(raw, parse_float=D, parse_constant=invalid)
    if not isinstance(data, dict) or data.get("schema") != 4:
        raise ValueError("Invalid snapshot")
    for row in [data, *data.get("daily", [])]:
        for key in (
            "prediction",
            "minutes",
            "net_amount",
            "billed_amount",
            "estimated_amount",
            "estimate",
        ):
            if row.get(key) is not None:
                n = D(row[key])
                if not n.is_finite() or n < 0 or abs(n.adjusted()) > 100:
                    raise ValueError("Invalid snapshot amount")
    return data


def save(root, path, data):
    path = relative(path)
    encoded = json.dumps(_to_json_compatible(data), allow_nan=False, ensure_ascii=False).encode()
    if not data.get("repository") or redact(encoded.decode()) != encoded.decode():
        raise ValueError(tr("A valid snapshot is required.", "É necessária uma coleta válida."))
    if len(encoded) > MAX_BYTES:
        raise ValueError("Snapshot too large")
    with directory(root, path.parent) as fd:
        write(fd, path.name, encoded)
    with directory(root, HISTORY, create=True) as fd:
        write(fd, f"{time.time_ns()}-{secrets.token_hex(8)}.json", encoded)


def _load(root, name):
    path = relative(name)
    with directory(root, path.parent) as fd:
        return _parse(read(fd, path.name, MAX_BYTES)[0])


def snapshots(root):
    try:
        with directory(root, HISTORY) as fd:
            return [
                _parse(read(fd, file, MAX_BYTES)[0])
                for file in sorted(os.listdir(fd))
                if file.endswith(".json")
            ]
    except FileNotFoundError:
        return []


def history(docs):
    """Latest observation wins for overlapping days. Never add overlapping windows."""
    days = {}
    for doc in docs:
        for row in doc.get("daily", []):
            days[doc["repository"], row["date"]] = {
                "repository": doc["repository"],
                "date": row["date"],
                "minutes": row["minutes"],
                "net_amount": row["net_amount"],
            }
    months = defaultdict(list)
    for (repo, day), row in sorted(days.items()):
        months[repo, day[:7]].append(row)
    out = []
    for (repo, month), rows in months.items():
        out.extend(rows)
        out.append(
            {
                "repository": repo,
                "date": month,
                "minutes": sum(D(r["minutes"]) for r in rows)
                if all(r["minutes"] is not None for r in rows)
                else None,
                "net_amount": None
                if any(r["net_amount"] is None for r in rows)
                else sum(D(r["net_amount"]) for r in rows),
                "days": len(rows),
            }
        )
    return out


def compare_saved(saved, docs):
    """Only match an elapsed forecast horizon, repository, currency and compute scope."""
    prediction = saved.get("prediction")
    if prediction is not None:
        prediction = D(prediction)
    if prediction is None or not docs:
        return compare(prediction, None, status="UNAVAILABLE")
    for doc in reversed(docs):
        if saved["repository"] != doc["repository"] or saved["currency"] != doc["currency"]:
            continue
        if (
            doc["window_start"] != saved["forecast_start"] + "T00:00:00+00:00"
            or doc["window_end"] != saved["forecast_end"] + "T00:00:00+00:00"
        ):
            continue
        if date.fromisoformat(saved["forecast_end"]) > datetime.now(UTC).date():
            break
        if datetime.fromisoformat(saved["collected_at"]).date() >= date.fromisoformat(
            saved["forecast_start"]
        ):
            return compare(prediction, None, status="UNAVAILABLE")
        if datetime.fromisoformat(doc["collected_at"]).date() < date.fromisoformat(
            saved["forecast_end"]
        ):
            continue
        actual = doc.get("billed_amount")
        return compare(
            prediction,
            D(actual) if actual is not None else None,
            status="STALE"
            if datetime.now(UTC) - datetime.fromisoformat(doc["collected_at"]) > timedelta(hours=48)
            else doc["billing_status"],
        )
    return compare(prediction, None, status="UNAVAILABLE")


def mark_stale(info):
    if datetime.now(UTC) - datetime.fromisoformat(info["collected_at"]) > timedelta(hours=48):
        info.update(billing_status="STALE", confidence="low")
        info["reconciliation"] = dict(info["reconciliation"], status="STALE")
        info["uncertainties"] = list(dict.fromkeys([*info["uncertainties"], "stale_snapshot"]))
    return info


def local(args, current):
    root = workspace(args.target)
    docs = snapshots(root)
    selected = args.repo or args.repository
    if selected:
        docs = [d for d in docs if d["repository"].lower() == selected.lower()]
    if current:
        docs.append(current)
    info = (
        dict(docs[-1])
        if docs
        else {
            "schema": 4,
            "billing_status": "UNAVAILABLE",
            "usage_status": "UNAVAILABLE",
            "confidence": "low",
            "uncertainties": ["no_snapshot"],
            "days_analyzed": 0,
            "days_tested": 0,
            "daily": [],
            "items": [],
            "prediction": None,
            "reconciliation": compare(None, None, status="UNAVAILABLE"),
        }
    )
    if not current and docs:
        mark_stale(info)
    if args.reconcile and docs and not args.compare:
        for saved in reversed(docs):
            pair = compare_saved(saved, [info])
            if pair["status"] in ("RECONCILED", "STALE", "PARTIAL"):
                info["comparison"] = pair
                break
    if args.save_forecast:
        if docs:
            save(root, args.save_forecast, info)
        else:
            # Record explicit unavailability without treating the export as a measurement.
            path = relative(args.save_forecast)
            with directory(root, path.parent) as fd:
                write(fd, path.name, json.dumps(info).encode())
    if args.compare:
        saved = _load(root, args.compare)
        info["comparison"] = compare_saved(saved, docs)
        info["comparison"]["repository"] = saved.get("repository")
        info["comparison"]["start"] = saved.get("forecast_start")
        info["comparison"]["end"] = saved.get("forecast_end")
    return dict(evidence=info, **({"history": history(docs)} if args.history else {}))


def summary(d):
    unknown = tr("unavailable", "indisponível")

    def v(key, source=None):
        x = (source or d).get(key)
        if key == "confidence" and x in ("high", "medium", "low"):
            return tr(x, {"high": "alta", "medium": "média", "low": "baixa"}[x])
        if key == "forecast" and x == "weekday":
            return tr("weekday", "dia da semana")
        return str(x) if x is not None else unknown

    c = d.get("comparison", d["reconciliation"])
    lines = [
        tr("Repository", "Repositório") + "  " + v("repository"),
        tr("Reconciliation", "Reconciliação")
        + " · "
        + v("status", c)
        + " · "
        + v("billing_status"),
        tr("Forecast (30 days)", "Previsão (30 dias)")
        + "  "
        + v("prediction")
        + " "
        + v("currency")
        + " · "
        + v("forecast", d.get("source")),
        tr("Observed minutes", "Minutos observados")
        + "  "
        + v("observed_minutes")
        + " · GitHub Actions",
        tr("Observed cost", "Custo observado") + "  " + v("observed_cost"),
        tr("Estimated compute", "Computação estimada")
        + "  "
        + v("estimated_amount")
        + " · "
        + v("estimated", d.get("source")),
        tr("Billing net", "Faturamento líquido") + "  " + v("official", c) + " · GitHub Billing",
        tr("Effective payment", "Pagamento efetivo") + "  " + v("effective_paid_amount"),
        tr("Storage / total", "Armazenamento / total")
        + "  "
        + v("storage_amount")
        + " / "
        + v("total_amount"),
        tr("Potential savings", "Economia potencial") + "  " + unknown,
        tr(
            ("Saved forecast" if "comparison" in d else "Window estimate")
            + " / difference / absolute error (%)",
            ("Previsão salva" if "comparison" in d else "Estimativa da janela")
            + " / diferença / erro absoluto (%)",
        )
        + "  "
        + " / ".join(v(k, c) for k in ("prediction", "difference", "error_percentage")),
        tr(
            "Daily backtest · MAPE (%) / confidence / days tested / analyzed",
            "Teste diário · erro médio (%) / confiança / dias testados / analisados",
        )
        + "  "
        + " / ".join(v(k) for k in ("mape", "confidence", "days_tested", "days_analyzed")),
    ]
    reasons = {
        "missing_estimate": tr("estimate unavailable", "estimativa indisponível"),
        "short_history": tr("under 21 days", "menos de 21 dias"),
        "incomplete_data": tr("incomplete data", "dados incompletos"),
        "few_comparable_days": tr("fewer than 7 test days", "menos de 7 dias de teste"),
        "missing_daily_billing": tr("missing daily billing", "faturamento diário ausente"),
        "billing_permission": tr("Billing access denied", "sem acesso ao faturamento"),
        "incomplete_pair": tr("missing comparable value", "falta valor comparável"),
        "currency_mismatch": tr("different currencies", "moedas distintas"),
        "zero_denominator": tr("zero official amount", "valor oficial zero"),
        "calendar_gap": tr("calendar gap", "lacuna no histórico"),
        "no_snapshot": tr("no local history", "sem histórico local"),
        "above_target": tr("error above target", "erro acima da meta"),
        "stale_snapshot": tr("older than 48 hours", "mais de 48 horas"),
    }
    if "comparison" in d:
        lines.append(tr("Matched Billing", "Faturamento correspondente") + "  " + v("official", c))
    if c.get("repository"):
        lines.append(
            tr("Saved window", "Janela salva")
            + "  "
            + v("repository", c)
            + "  "
            + v("start", c)
            + " → "
            + v("end", c)
        )
    if d.get("uncertainties") or c.get("reason"):
        lines.append(
            tr("Uncertainty", "Incerteza")
            + "  "
            + ", ".join(
                reasons.get(k, k)
                for k in [*d.get("uncertainties", []), *([c["reason"]] if c.get("reason") else [])]
            )
        )
    return lines


def align_forecast(forecast, info):
    """Use the same compute baseline for output, opt-in gates and snapshots."""
    from dataclasses import replace

    amount = info["prediction"]
    minutes = info["seasonal"]["projected_minutes"]
    start = date.fromisoformat(info["forecast_start"])
    from .reconciliation import weekday

    runners = []
    for sku, observed, _, share in forecast.by_runner:
        sample = [{"date": r["date"], "qty": r["by_runner"].get(sku, D(0))} for r in info["daily"]]
        projected = sum(
            (weekday(sample, start + timedelta(days=n), "qty") for n in range(30)), D(0)
        )
        runners.append((sku, observed, projected, share))
    return replace(
        forecast,
        model="weekday",
        by_runner=tuple(runners),
        estimated_amount_baseline=amount,
        estimated_amount_low=amount * D("0.8"),
        estimated_amount_high=amount * D("1.25"),
        projected_minutes_baseline=minutes,
        projected_minutes_low=minutes * D("0.8"),
        projected_minutes_high=minutes * D("1.25"),
    )
