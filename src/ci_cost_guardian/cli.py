"""Interface de linha de comando (CLI) do CI Cost Guardian."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from ci_cost_guardian.engine import analyze_path
from ci_cost_guardian.models import Severity
from ci_cost_guardian.reporter import format_json_report, format_text_report

SEVERITY_RANK: dict[Severity, int] = {
    "info": 0,
    "low": 1,
    "medium": 2,
    "high": 3,
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ci-cost-guardian",
        description=(
            "Analisador estático somente leitura de workflows do GitHub Actions "
            "para identificar configurações potencialmente custosas ou redundantes."
        ),
    )
    parser.add_argument(
        "target",
        nargs="?",
        default=".",
        help="Caminho para um arquivo .yml, pasta .github/workflows ou raiz do repositório (padrão: .).",
    )
    parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="Formato de saída do relatório (padrão: text).",
    )
    parser.add_argument(
        "--fail-on",
        choices=("none", "info", "low", "medium", "high"),
        default="none",
        help="Retorna código de saída 1 se houver achados com severidade >= ao limite escolhido.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        report = analyze_path(args.target)
    except FileNotFoundError as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 2

    output = format_json_report(report) if args.format == "json" else format_text_report(report)
    print(output)

    if args.fail_on != "none":
        threshold = SEVERITY_RANK[args.fail_on]
        if any(SEVERITY_RANK[f.severity] >= threshold for f in report.findings):
            return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
