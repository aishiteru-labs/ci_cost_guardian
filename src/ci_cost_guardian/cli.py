"""Interface de linha de comando (CLI) do CI Cost Guardian."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from importlib.resources import as_file, files
from time import perf_counter_ns

from ci_cost_guardian import __version__, changes, extensions, ledger
from ci_cost_guardian.analyzers.usage import GitHubUsageAnalyzer
from ci_cost_guardian.cost_models import (
    BilledCost,
    CostDivergenceReason,
    CostReconciliation,
    TimePeriod,
)
from ci_cost_guardian.engine import analyze_path
from ci_cost_guardian.forecast import (
    BudgetCheck,
    CostForecast,
    build_forecast,
    evaluate_budget,
    forecast_to_dict,
    format_forecast_summary,
    format_forecast_text,
    validate_budget,
)
from ci_cost_guardian.html_report import format_html_report
from ci_cost_guardian.i18n import language, tr
from ci_cost_guardian.models import Severity
from ci_cost_guardian.patches import format_patches
from ci_cost_guardian.pricing import CostCalculator, reconcile
from ci_cost_guardian.providers.base import (
    ProviderError,
    ProviderPermissionError,
    ProviderRateLimitError,
)
from ci_cost_guardian.providers.github import GitHubActionsProvider
from ci_cost_guardian.providers.github.billing import repository_billing
from ci_cost_guardian.providers.github.client import identifier
from ci_cost_guardian.reporter import (
    format_json_report,
    format_plain_report,
    format_sarif_report,
    format_text_report,
    with_costs,
)

from .parser import WorkflowParseError
from .redaction import redact
from .safe_files import LocalError

SEVERITY_RANK: dict[Severity, int] = {
    "info": 0,
    "low": 1,
    "medium": 2,
    "high": 3,
}


def build_parser() -> argparse.ArgumentParser:
    """Create the parser for the active display language."""
    parser = argparse.ArgumentParser(
        allow_abbrev=False,
        add_help=False,
        prog="ci-cost-guardian",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        usage=tr("%(prog)s [target|demo] [options]", "%(prog)s [alvo] [opções]"),
        description=(
            tr(
                "Check GitHub, Gitea, Forgejo, GitLab CI and CircleCI workflows. Offline and read-only by default.",
                "Analise workflows do GitHub, Gitea, Forgejo, GitLab CI e CircleCI. Por padrão, a análise é local e somente leitura.",
            )
        ),
        epilog=(
            tr(
                "Examples\n  ci-cost-guardian demo\n  ci-cost-guardian . --verbose\n  ci-cost-guardian . --format json | python3 -m json.tool\n\nDocumentation  https://github.com/aishiteru-labs/ci_cost_guardian#readme",
                "Exemplos\n  ci-cost-guardian demo\n"
                "  ci-cost-guardian .\n"
                "  ci-cost-guardian .github/workflows --verbose\n"
                "  ci-cost-guardian . --format json | python3 -m json.tool\n\n"
                "Documentação  https://github.com/aishiteru-labs/ci_cost_guardian#readme",
            )
        ),
    )
    parser.add_argument(
        "-h", "--help", action="help", help=tr("Show help and exit.", "Mostrar esta ajuda e sair.")
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
        help=tr("Show the installed version and exit.", "Mostrar a versão instalada e sair."),
    )
    parser.add_argument(
        "target",
        metavar=tr("target", "alvo"),
        nargs="?",
        default=".",
        help=tr(
            "YAML file, workflows directory, repository root (default .) or demo.",
            "Arquivo YAML, pasta de workflows ou raiz do repositório (padrão: .).",
        ),
    )
    parser.add_argument(
        "--lang",
        choices=("en", "pt-BR"),
        default="en",
        help=tr("Terminal language (default en).", "Idioma do terminal (padrão en)."),
    )
    parser.add_argument(
        "--repository",
        metavar="OWNER/REPO",
        help=tr(
            "Local checkout identity for reusable workflow calls (offline).",
            "Identidade local para chamadas de workflows reutilizáveis (offline).",
        ),
    )
    output = parser.add_mutually_exclusive_group()
    output.add_argument(
        "--format",
        choices=("text", "json", "sarif", "html"),
        default="text",
        help=tr(
            "Text, JSON, offline HTML or SARIF 2.1.0 for Code Scanning.",
            "Texto, JSON, HTML offline ou SARIF 2.1.0 para Code Scanning.",
        ),
    )
    output.add_argument(
        "--patch",
        dest="format",
        action="store_const",
        const="patch",
        help=tr(
            "Print safe YAML suggestions as unified diffs. Review before applying.",
            "Exibe sugestões seguras em diff unificado. Revise antes de aplicar.",
        ),
    )
    output.add_argument(
        "--plain",
        dest="format",
        action="store_const",
        const="plain",
        help=tr(
            "One TSV row per finding without a header or colors.",
            "Um achado por linha em TSV, sem cabeçalho ou cores.",
        ),
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help=tr(
            "Show evidence, assumptions and validation steps for every finding.",
            "Mostrar evidências, premissas e validações de todos os achados em texto.",
        ),
    )
    parser.add_argument(
        "--fail-on",
        choices=("none", "info", "low", "medium", "high"),
        default="none",
        help=tr(
            "Exit with status 1 at or above this severity.",
            "Retorna código de saída 1 se houver achados com severidade >= ao limite escolhido.",
        ),
    )
    parser.add_argument(
        "--no-color",
        action="store_true",
        help=tr(
            "Disable ANSI colors in text output.", "Desativar cores ANSI no relatório de texto."
        ),
    )
    group = parser.add_argument_group(
        tr(
            "GitHub Actions (optional, public history works anonymously)",
            "GitHub Actions (opcional, histórico público aceita acesso anônimo)",
        )
    )
    group.add_argument(
        "--with-usage",
        action="store_true",
        help=tr("Fetch run history over HTTPS.", "Consultar histórico via HTTPS."),
    )
    group.add_argument(
        "--repo", metavar="OWNER/REPO", help=tr("Remote repository.", "Repositório remoto.")
    )
    group.add_argument(
        "--forecast-days",
        metavar="N",
        type=int,
        help=tr(
            "Project 30 days from N complete UTC days (1–90). Requires --with-usage and --repo. "
            "Authenticated forecasts query Billing unless --no-billing is set.",
            "Projete 30 dias a partir de N dias UTC completos (1–90). Exige --with-usage e --repo. "
            "Com autenticação, consulta o faturamento salvo se usar --no-billing.",
        ),
    )
    group.add_argument(
        "--since",
        help=tr(
            "Inclusive start as a UTC date or ISO 8601 timestamp with offset.",
            "Início inclusivo, data UTC ou ISO 8601 com fuso.",
        ),
    )
    group.add_argument(
        "--until",
        help=tr(
            "Exclusive end as a UTC date or ISO 8601 timestamp with offset.",
            "Fim exclusivo, data UTC ou ISO 8601 com fuso.",
        ),
    )
    billing = group.add_mutually_exclusive_group()
    billing.add_argument(
        "--no-billing",
        action="store_true",
        help=tr(
            "Skip automatic Billing queries for authenticated forecasts.",
            "Desative a consulta automática de faturamento em previsões autenticadas.",
        ),
    )
    billing.add_argument(
        "--billing-scope",
        choices=("organization", "user", "enterprise"),
        help=tr(
            "Choose a single billing scope for whole UTC days.",
            "Escolha um escopo de faturamento para dias UTC completos.",
        ),
    )
    group.add_argument(
        "--billing-account",
        help=tr(
            "Billing account (required for enterprise).",
            "Conta de cobrança (obrigatória para enterprise).",
        ),
    )
    group.add_argument(
        "--max-pages",
        type=int,
        help=tr(
            "Pages per list (default 10, maximum 100).",
            "Páginas por listagem (padrão 10, máximo 100).",
        ),
    )
    group.add_argument(
        "--public",
        action="store_true",
        help=tr("Model a public repository.", "Simular repositório público."),
    )
    allowance = group.add_mutually_exclusive_group()
    allowance.add_argument(
        "--allowance-minutes",
        help=tr(
            "Apply a legacy weighted minute allowance.",
            "Simular franquia legada de minutos ponderados.",
        ),
    )
    allowance.add_argument(
        "--allowance-usd",
        help=tr(
            "Compute allowance in USD for this window.",
            "Franquia de computação em USD disponível para a janela.",
        ),
    )
    group.add_argument(
        "--credits",
        help=tr(
            "Credit balance in USD for this window.", "Saldo de créditos em USD para a janela."
        ),
    )
    budget = parser.add_argument_group(tr("Forecast budget", "Orçamento da previsão"))
    budget.add_argument(
        "--max-projected-minutes",
        metavar="N",
        help=tr(
            "Baseline minute limit. Requires --forecast-days.",
            "Limite de minutos do cenário base. Exige --forecast-days.",
        ),
    )
    budget.add_argument(
        "--max-projected-usd",
        metavar="AMOUNT",
        help=tr(
            "Baseline estimate limit in USD. Requires --forecast-days.",
            "Limite da estimativa base em USD. Exige --forecast-days.",
        ),
    )
    budget.add_argument(
        "--budget-warn-pct",
        metavar="PCT",
        help=tr(
            "Warn at this percentage of a limit (1–100, default 80).",
            "Alertar neste percentual do limite (1–100, padrão 80).",
        ),
    )
    budget.add_argument(
        "--fail-on-budget",
        action="store_true",
        help=tr(
            "Exit 1 if a projected limit is exceeded.",
            "Sair com código 1 se uma projeção ultrapassar o limite.",
        ),
    )
    extensions.add_options(parser)
    return parser


def _budget_options(args: argparse.Namespace) -> None:
    has_limit = (
        bool(args.extra_limits)
        or args.max_projected_minutes is not None
        or args.max_projected_usd is not None
    )
    if not has_limit:
        if args.budget_warn_pct is not None or args.fail_on_budget:
            raise ValueError(
                tr(
                    "Use --budget-warn-pct or --fail-on-budget with --max-projected-minutes or --max-projected-usd.",
                    "Use --budget-warn-pct ou --fail-on-budget com --max-projected-minutes ou --max-projected-usd.",
                )
            )
        return
    if args.forecast_days is None:
        raise ValueError(
            tr(
                "Budget limits require --forecast-days.",
                "Limites de orçamento exigem --forecast-days.",
            )
        )
    if args.budget_warn_pct is None:
        args.budget_warn_pct = "80"
    for field in ("max_projected_minutes", "max_projected_usd", "budget_warn_pct"):
        raw = getattr(args, field)
        if raw is not None:
            try:
                setattr(args, field, Decimal(raw))
            except InvalidOperation:
                flag = "--" + field.replace("_", "-")
                raise ValueError(
                    tr(f"Invalid decimal for {flag}.", f"Decimal inválido para {flag}.")
                ) from None
    validate_budget(args.max_projected_minutes, args.max_projected_usd, args.budget_warn_pct)


def _timestamp(value: str) -> datetime:
    """Interpret dates at midnight UTC and retain explicit offsets."""
    dt = datetime.fromisoformat(value)
    if len(value) == 10:
        return dt.replace(tzinfo=UTC)
    return dt


def _validate(args: argparse.Namespace) -> None:
    """Reject incompatible output modes and invalid usage windows."""
    extensions.validate(args)
    _budget_options(args)
    if args.repository is not None:
        if args.repository.count("/") != 1:
            raise ValueError(tr("Expected --repository OWNER/REPO.", "Use --repository DONO/REPO."))
        for part in args.repository.split("/"):
            identifier(part)
    if args.verbose and args.format != "text":
        raise ValueError(
            tr("Use --verbose with --format text.", "Use --verbose com --format text.")
        )
    if args.format in ("plain", "patch") and args.with_usage:
        raise ValueError(
            tr(
                "Use --format text or --format json with --with-usage.",
                "Use --format text ou --format json com --with-usage.",
            )
        )
    if args.forecast_days is not None:
        if not args.with_usage or not args.repo:
            raise ValueError(
                tr(
                    "--forecast-days requires --with-usage and --repo OWNER/REPO.",
                    "--forecast-days exige --with-usage e --repo DONO/REPO.",
                )
            )
        if args.since is not None or args.until is not None:
            raise ValueError(
                tr(
                    "Use --forecast-days without --since or --until.",
                    "Use --forecast-days sem --since ou --until.",
                )
            )
        if not 1 <= args.forecast_days <= 90:
            raise ValueError(
                tr(
                    "--forecast-days must be between 1 and 90.",
                    "--forecast-days deve estar entre 1 e 90.",
                )
            )
        today = datetime.now(UTC).date()
        args.until = today.isoformat()
        args.since = (today - timedelta(days=args.forecast_days)).isoformat()
    extras = (
        args.repo,
        args.since,
        args.until,
        args.billing_scope,
        args.billing_account,
        args.max_pages,
        args.allowance_minutes,
        args.allowance_usd,
        args.credits,
    )
    if not args.with_usage:
        if args.public or args.no_billing or any(x is not None for x in extras):
            raise ValueError(
                tr(
                    "History options require --with-usage.",
                    "As opções de histórico exigem --with-usage.",
                )
            )
        return
    if not (args.repo and args.since and args.until and args.repo.count("/") == 1):
        raise ValueError(
            tr(
                "Provide --repo OWNER/REPO, --since and --until.",
                "Informe --repo OWNER/REPO, --since e --until.",
            )
        )
    owner, repo = args.repo.split("/")
    identifier(owner)
    identifier(repo)
    if args.max_pages is not None and not 1 <= args.max_pages <= 100:
        raise ValueError(
            tr("--max-pages must be between 1 and 100.", "--max-pages deve estar entre 1 e 100.")
        )
    period = TimePeriod(_timestamp(args.since), _timestamp(args.until))
    if period.start >= period.end:
        raise ValueError(
            tr("--until must be later than --since.", "--until deve ser posterior a --since.")
        )
    args.period = period
    if args.billing_scope:
        if period.start.time() != datetime.min.time() or period.end.time() != datetime.min.time():
            raise ValueError(
                tr(
                    "Billing requires UTC midnight boundaries.",
                    "Billing requer datas à meia-noite UTC.",
                )
            )
        if args.billing_scope == "enterprise" and not args.billing_account:
            raise ValueError(
                tr(
                    "Provide --billing-account for enterprise.",
                    "Informe --billing-account para enterprise.",
                )
            )
        args.billing_account = identifier(args.billing_account or owner)
        if (
            args.billing_scope != "enterprise"
            and args.billing_account.casefold() != owner.casefold()
        ):
            raise ValueError(
                tr(
                    "The account must match the owner.",
                    "A conta deve corresponder ao proprietário.",
                )
            )
    elif args.billing_account:
        raise ValueError(
            tr(
                "--billing-account requires --billing-scope.",
                "--billing-account requer --billing-scope.",
            )
        )
    for field in ("allowance_minutes", "allowance_usd", "credits"):
        raw = getattr(args, field)
        amount = Decimal(raw if raw is not None else "0")
        if (
            not amount.is_finite()
            or amount < 0
            or abs(amount.adjusted()) > 15
            or len(amount.as_tuple().digits) > 18
        ):
            raise ValueError(tr("Invalid balance.", "Saldo inválido."))
        setattr(args, field, amount)


def _repository_bill(provider: GitHubActionsProvider, args: argparse.Namespace) -> BilledCost:
    """Use one explicit scope or try both owner types without merging their amounts."""
    owner = args.repo.split("/")[0]
    if args.auth_source == "unauthenticated":
        return BilledCost(
            "github",
            "repository",
            "unavailable",
            unavailable_reason=tr(
                "Billing requires GITHUB_TOKEN or gh auth login with read access.",
                "Faturamento exige GITHUB_TOKEN ou gh auth login com permissão de leitura.",
            ),
        )
    scopes = (args.billing_scope,) if args.billing_scope else ("organization", "user")
    for scope in scopes:
        fallback = not args.billing_scope and scope == "organization"
        try:
            result = provider.fetch_billing_usage(scope, args.billing_account or owner, args.period)
        except ProviderPermissionError:
            if fallback:
                continue
            raise
        if result.status == "unavailable":
            # Older provider results may only carry a sanitized HTTP status.
            denied = result.access_denied or (result.unavailable_reason or "").startswith(
                ("HTTP 403", "HTTP 404")
            )
            if fallback and (denied or not result.unavailable_reason):
                continue
            args.billing_denied = denied
        args.billing_result = result
        return repository_billing(result, args.repo, args.period)
    raise AssertionError("No billing scope selected")


def _collect(args: argparse.Namespace, provider=None) -> CostReconciliation:
    """Collect history and billing separately after explicit opt-in."""
    provider = provider if provider is not None else GitHubActionsProvider()
    args.auth_source = provider.client.auth_source
    args.billing_requested = bool(args.billing_scope) or (
        args.forecast_days is not None
        and not args.no_billing
        and args.auth_source != "unauthenticated"
    )
    owner, repo = args.repo.split("/")
    observed = estimated = billed = None
    errors = []
    try:
        data = provider.fetch_workflow_usage(
            owner, repo, args.period, max_pages=args.max_pages or 10
        )
        observed = GitHubUsageAnalyzer().analyze(data, args.repo, args.period)
        estimated = CostCalculator().estimate(
            observed,
            public=args.public,
            allowance_minutes=args.allowance_minutes,
            allowance_usd=args.allowance_usd,
            credits=args.credits,
        )
    except ProviderError as exc:
        message = redact(str(exc))
        if isinstance(exc, ProviderRateLimitError):
            message += tr(
                f" Retry in {exc.retry_after_seconds} s.", f" Aguarde {exc.retry_after_seconds} s."
            )
        errors.append(CostDivergenceReason("PROVIDER_ERROR", message))
    if args.billing_requested:
        try:
            billed = _repository_bill(provider, args)
        except ProviderPermissionError:
            args.billing_denied = True
            billed = BilledCost(
                "github",
                "repository",
                "unavailable",
                unavailable_reason=tr("Billing access denied.", "Acesso ao faturamento negado."),
            )
        except ProviderError as exc:
            message = redact(str(exc))
            if isinstance(exc, ProviderRateLimitError):
                message += tr(
                    f" Retry in {exc.retry_after_seconds} s.",
                    f" Aguarde {exc.retry_after_seconds} s.",
                )
            errors.append(CostDivergenceReason("BILLING_PROVIDER_ERROR", message))
    rec = reconcile(observed, estimated, billed)
    if args.billing_requested and billed is None:
        rec = replace(
            rec, divergences=tuple(d for d in rec.divergences if d.code != "BILLING_UNAVAILABLE")
        )
    return replace(rec, divergences=(*rec.divergences, *errors)) if errors else rec


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI with an invocation-scoped language."""
    argv = list(sys.argv[1:] if argv is None else argv)
    selector = argparse.ArgumentParser(add_help=False, allow_abbrev=False, prog="ci-cost-guardian")
    selector.add_argument("--lang", default="en")
    opts, _ = selector.parse_known_args(argv)
    with language(opts.lang):
        if any(redact(value) != value for value in argv):
            print(
                tr("Sensitive argument rejected.", "Argumento sensível rejeitado."), file=sys.stderr
            )
            return 2
        return _main(argv)


def _main(argv: Sequence[str]) -> int:
    """Validate options before opening a workflow or contacting the provider."""
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        _validate(args)
    except (ValueError, InvalidOperation, OverflowError) as exc:
        parser.error(
            tr(f"{exc} See ci-cost-guardian --help.", f"{exc} Consulte ci-cost-guardian --help.")
        )

    if args.target == "demo" and args.with_usage:
        parser.error(
            tr(
                "The demo runs offline. Remove --with-usage.",
                "A demonstração é offline. Remova --with-usage.",
            )
        )
    # Preserve the established machine report locale.
    with language(args.lang if args.format in ("plain", "text", "patch", "html") else "pt-BR"):
        try:
            return _run(args)
        except (
            OSError,
            EOFError,
            ValueError,
            KeyError,
            TypeError,
            ArithmeticError,
            WorkflowParseError,
            RecursionError,
            AttributeError,
        ) as exc:
            if not (args.edit or args.ledger):
                raise
            message = tr(
                "Local operation stopped. Check consent, paths, conflicts and backups.",
                "Operação local interrompida. Confira a confirmação, os caminhos, os conflitos e backups.",
            )
            print(str(exc) if isinstance(exc, LocalError) else message, file=sys.stderr)
            return 2


def _action_summary(forecast: CostForecast, checks: tuple[BudgetCheck, ...]) -> None:
    """Only the composite Action opts into appending the runner's step summary."""
    path = os.getenv("GITHUB_STEP_SUMMARY")
    if os.getenv("CCG_ACTION_SUMMARY") != "1" or not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as summary:
            summary.write(format_forecast_summary(forecast, checks))
    except OSError:
        print(
            tr("Warning: cannot write step summary.", "Aviso: falha ao gravar o resumo da etapa."),
            file=sys.stderr,
        )


def _run(args: argparse.Namespace) -> int:
    """Run a static scan, then only the optional operations selected by the user."""
    parse_times = []
    extra = {}
    current = None
    sources = {} if args.format == "patch" or args.edit else None
    started = perf_counter_ns()
    try:
        if args.target == "demo":
            sample = files("ci_cost_guardian").joinpath("data/demo_express_ci.yml")
            with as_file(sample) as path:
                report = analyze_path(path, sources=sources, parse_times=parse_times)
        else:
            report = analyze_path(
                args.target,
                repository=args.repository or args.repo,
                sources=sources,
                parse_times=parse_times,
            )
    except OSError as exc:
        print(
            tr(
                f"Error: {exc}\nCheck the path or run ci-cost-guardian .",
                f"Erro: {exc}\nConfira o caminho ou execute ci-cost-guardian .",
            ),
            file=sys.stderr,
        )
        return 2

    if args.edit:
        with language(args.lang):
            extra["changes"] = changes.execute(args, report, sources)
        if extra["changes"]["files"]:
            report = analyze_path(args.target, repository=args.repository)
    if args.format in ("text", "plain", "patch"):
        for error in report.errors:
            print(
                tr(
                    f"Error: {error.file_path!r} — {error.message!r}",
                    f"Erro: {error.file_path!r} — {error.message!r}",
                ),
                file=sys.stderr,
            )
    if args.format == "patch":
        output, messages = format_patches(
            args.target, sources, report.findings, args.target == "demo"
        )
        for message in messages:
            print(redact(message), file=sys.stderr)
    elif args.format == "plain":
        output = format_plain_report(report)
    elif args.format == "text":
        output = format_text_report(
            report,
            no_color=args.no_color,
            with_usage=args.with_usage,
            verbose=args.verbose,
            include_errors=False,
            elapsed_ms=Decimal(perf_counter_ns() - started) / 1_000_000,
        )
        if args.edit:
            output = output.replace(
                tr("read-only", "somente leitura"), tr("local edits", "alterações locais"), 1
            )
    elif args.format == "html":
        output = format_html_report(report, sum(parse_times))
        if args.with_usage or args.edit:
            output = output.replace(
                "● Offline · " + tr("Read-only", "Somente leitura"),
                "● "
                + ("GitHub API" if args.with_usage else tr("Local edits", "Alterações locais")),
            )
    elif args.format == "sarif":
        output = format_sarif_report(report)
    else:
        output = format_json_report(report)
    checks: tuple[BudgetCheck, ...] = ()
    if args.with_usage:
        args.auth_source = None
        args.billing_requested = bool(args.billing_scope)
        args.billing_denied = False
        costs = _collect(args)
        forecast = None
        if args.forecast_days is not None:
            with language(args.lang):
                forecast = build_forecast(
                    costs,
                    args.forecast_days,
                    auth_source=args.auth_source,
                    billing_denied=args.billing_denied,
                    billing_disabled=args.no_billing,
                )
                current = ledger.snapshot(args, costs, forecast)
                if current["source"]["forecast"] == "weekday":
                    forecast = ledger.align_forecast(forecast, current)
                if args.budget_warn_pct is not None:
                    checks = evaluate_budget(
                        forecast,
                        max_minutes=args.max_projected_minutes,
                        max_usd=args.max_projected_usd,
                        warn_pct=args.budget_warn_pct,
                        limits=args.extra_limits,
                        evidence=current,
                        gate="fail" if args.fail_on_budget else "warn",
                    )
                    for check in checks:
                        if check.status == "unavailable":
                            print(tr("Warning: ", "Aviso: ") + check.message, file=sys.stderr)
                _action_summary(forecast, checks)
        if current is None:
            current = ledger.snapshot(args, costs)
        extra["evidence"] = current
        if args.format in ("text", "json"):
            output = with_costs(
                output,
                costs,
                as_json=args.format == "json",
                no_color=args.no_color,
                billing_requested=args.billing_requested,
                auth_source=args.auth_source,
                forecast_data=forecast_to_dict(forecast, checks)
                if forecast and args.format == "json"
                else None,
            )
        else:
            extra["cost_analysis"] = {
                "auth_source": args.auth_source,
                "observed_minutes": current["observed_minutes"],
                "estimated": current["estimated_amount"],
                "billed": current["billed_amount"],
            }
            if forecast:
                extra["forecast"] = forecast_to_dict(forecast, checks)
        if forecast and args.format == "text":
            output += "\n\n" + format_forecast_text(
                forecast, no_color=args.no_color, budget_checks=checks
            )
    if args.ledger:
        extra.update(ledger.local(args, current))
    with language(args.lang):
        output = extensions.render(output, args.format, extra)
    if output:
        print(redact(output), end="" if args.format == "patch" else "\n")

    if args.fail_on_budget and any(check.status == "fail" for check in checks):
        return 1
    if args.fail_on != "none":
        threshold = SEVERITY_RANK[args.fail_on]
        if any(SEVERITY_RANK[f.severity] >= threshold for f in report.findings):
            return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
