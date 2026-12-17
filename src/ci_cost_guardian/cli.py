"""Interface de linha de comando (CLI) do CI Cost Guardian."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from time import perf_counter

from ci_cost_guardian import __version__
from ci_cost_guardian.analyzers.usage import GitHubUsageAnalyzer
from ci_cost_guardian.cost_models import CostDivergenceReason, TimePeriod
from ci_cost_guardian.engine import analyze_path
from ci_cost_guardian.models import Severity
from ci_cost_guardian.pricing import CostCalculator, reconcile
from ci_cost_guardian.providers.base import ProviderError, ProviderRateLimitError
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

SEVERITY_RANK: dict[Severity, int] = {
    "info": 0,
    "low": 1,
    "medium": 2,
    "high": 3,
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        allow_abbrev=False,
        add_help=False,
        prog="ci-cost-guardian",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        usage="%(prog)s [alvo] [opções]",
        description=(
            "Analise workflows do GitHub, Gitea e Forgejo. Por padrão, a análise é local e somente leitura."
        ),
        epilog=(
            "Exemplos\n"
            "  ci-cost-guardian .\n"
            "  ci-cost-guardian .github/workflows --verbose\n"
            "  ci-cost-guardian . --format json | python3 -m json.tool\n\n"
            "Documentação  https://github.com/aishiteru-labs/ci_cost_guardian#readme"
        ),
    )
    parser.add_argument("-h", "--help", action="help", help="Mostrar esta ajuda e sair.")
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
        help="Mostrar a versão instalada e sair.",
    )
    parser.add_argument(
        "target",
        metavar="alvo",
        nargs="?",
        default=".",
        help="Arquivo YAML, pasta de workflows ou raiz do repositório (padrão: .).",
    )
    output = parser.add_mutually_exclusive_group()
    output.add_argument(
        "--format",
        choices=("text", "json", "sarif"),
        default="text",
        help="Texto, JSON ou SARIF 2.1.0 para Code Scanning (somente análise estática).",
    )
    output.add_argument(
        "--plain",
        dest="format",
        action="store_const",
        const="plain",
        help="Um achado por linha em TSV, sem cabeçalho ou cores.",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Mostrar evidências, premissas e validações de todos os achados em texto.",
    )
    parser.add_argument(
        "--fail-on",
        choices=("none", "info", "low", "medium", "high"),
        default="none",
        help="Retorna código de saída 1 se houver achados com severidade >= ao limite escolhido.",
    )
    parser.add_argument(
        "--no-color", action="store_true", help="Desativar cores ANSI no relatório de texto."
    )
    group = parser.add_argument_group("GitHub Actions (opcional, requer GITHUB_TOKEN)")
    group.add_argument("--with-usage", action="store_true", help="Consultar histórico via HTTPS.")
    group.add_argument("--repo", metavar="OWNER/REPO", help="Repositório remoto.")
    group.add_argument("--since", help="Início inclusivo, data UTC ou ISO 8601 com fuso.")
    group.add_argument("--until", help="Fim exclusivo, data UTC ou ISO 8601 com fuso.")
    group.add_argument(
        "--billing-scope",
        choices=("organization", "user", "enterprise"),
        help="Consultar Billing em dias completos UTC.",
    )
    group.add_argument("--billing-account", help="Conta de cobrança (obrigatória para enterprise).")
    group.add_argument(
        "--max-pages", type=int, help="Páginas por listagem (padrão 10, máximo 100)."
    )
    group.add_argument("--public", action="store_true", help="Simular repositório público.")
    allowance = group.add_mutually_exclusive_group()
    allowance.add_argument(
        "--allowance-minutes", help="Simular franquia legada de minutos ponderados."
    )
    allowance.add_argument(
        "--allowance-usd", help="Franquia de computação em USD disponível para a janela."
    )
    group.add_argument("--credits", help="Saldo de créditos em USD para a janela.")
    return parser


def _timestamp(value):
    dt = datetime.fromisoformat(value)
    if len(value) == 10:
        return dt.replace(tzinfo=UTC)
    return dt


def _validate(args):
    if args.verbose and args.format != "text":
        raise ValueError("Use --verbose com --format text.")
    if args.format == "plain" and args.with_usage:
        raise ValueError("Use --format text ou --format json com --with-usage.")
    if args.format == "sarif" and args.with_usage:
        raise ValueError("SARIF cobre apenas achados estáticos. Use text ou json com --with-usage.")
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
        if args.public or any(x is not None for x in extras):
            raise ValueError("As opções de histórico exigem --with-usage.")
        return
    if not (args.repo and args.since and args.until and args.repo.count("/") == 1):
        raise ValueError("Informe --repo OWNER/REPO, --since e --until.")
    owner, repo = args.repo.split("/")
    identifier(owner)
    identifier(repo)
    if args.max_pages is not None and not 1 <= args.max_pages <= 100:
        raise ValueError("--max-pages deve estar entre 1 e 100.")
    period = TimePeriod(_timestamp(args.since), _timestamp(args.until))
    if period.start >= period.end:
        raise ValueError("--until deve ser posterior a --since.")
    args.period = period
    if args.billing_scope:
        if period.start.time() != datetime.min.time() or period.end.time() != datetime.min.time():
            raise ValueError("Billing requer datas à meia-noite UTC.")
        if args.billing_scope == "enterprise" and not args.billing_account:
            raise ValueError("Informe --billing-account para enterprise.")
        args.billing_account = identifier(args.billing_account or owner)
        if (
            args.billing_scope != "enterprise"
            and args.billing_account.casefold() != owner.casefold()
        ):
            raise ValueError("A conta deve corresponder ao proprietário.")
    elif args.billing_account:
        raise ValueError("--billing-account requer --billing-scope.")
    for field in ("allowance_minutes", "allowance_usd", "credits"):
        raw = getattr(args, field)
        amount = Decimal(raw if raw is not None else "0")
        if (
            not amount.is_finite()
            or amount < 0
            or abs(amount.adjusted()) > 15
            or len(amount.as_tuple().digits) > 18
        ):
            raise ValueError("Saldo inválido.")
        setattr(args, field, amount)


def _collect(args):
    provider = GitHubActionsProvider()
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
        message = str(exc)
        if isinstance(exc, ProviderRateLimitError):
            message += f" Aguarde {exc.retry_after_seconds} s."
        errors.append(CostDivergenceReason("PROVIDER_ERROR", message))
    if args.billing_scope:
        try:
            result = provider.fetch_billing_usage(
                args.billing_scope, args.billing_account, args.period
            )
            billed = repository_billing(result, args.repo, args.period)
        except ProviderError as exc:
            message = str(exc)
            if isinstance(exc, ProviderRateLimitError):
                message += f" Aguarde {exc.retry_after_seconds} s."
            errors.append(CostDivergenceReason("BILLING_PROVIDER_ERROR", message))
    rec = reconcile(observed, estimated, billed)
    return replace(rec, divergences=(*rec.divergences, *errors)) if errors else rec


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        _validate(args)
    except (ValueError, InvalidOperation, OverflowError) as exc:
        parser.error(f"{exc} Consulte ci-cost-guardian --help.")

    started = perf_counter()
    try:
        report = analyze_path(args.target)
    except FileNotFoundError as exc:
        print(f"Erro: {exc}\nConfira o caminho ou execute ci-cost-guardian .", file=sys.stderr)
        return 2

    if args.format in ("text", "plain"):
        for error in report.errors:
            print(f"Erro: {error.file_path!r} — {error.message!r}", file=sys.stderr)
    if args.format == "plain":
        output = format_plain_report(report)
    elif args.format == "text":
        output = format_text_report(
            report,
            no_color=args.no_color,
            with_usage=args.with_usage,
            verbose=args.verbose,
            include_errors=False,
            elapsed_ms=(perf_counter() - started) * 1000,
        )
    elif args.format == "sarif":
        output = format_sarif_report(report)
    else:
        output = format_json_report(report)
    if args.with_usage:
        output = with_costs(
            output,
            _collect(args),
            as_json=args.format == "json",
            no_color=args.no_color,
            billing_requested=bool(args.billing_scope),
        )
    if output:
        print(output)

    if args.fail_on != "none":
        threshold = SEVERITY_RANK[args.fail_on]
        if any(SEVERITY_RANK[f.severity] >= threshold for f in report.findings):
            return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
