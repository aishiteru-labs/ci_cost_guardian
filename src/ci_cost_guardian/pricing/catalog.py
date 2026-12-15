"""Tarifas de lista em USD por minuto. Franquia e tarifa têm unidades distintas."""

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from ci_cost_guardian.cost_models import ensure_utc_datetime

SOURCE = "https://docs.github.com/en/billing/reference/actions-runner-pricing"
HISTORY = "https://github.com/github/roadmap/issues/1196"


def nonnegative(value: Decimal) -> None:
    if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
        raise ValueError("Use Decimal finito e não negativo.")


@dataclass(frozen=True, slots=True)
class Rate:
    sku: str
    since: datetime
    unit_rate: Decimal
    allowance_multiplier: Decimal = Decimal(1)
    multiplier: Decimal = Decimal(1)
    source: str = SOURCE

    def __post_init__(self):
        object.__setattr__(self, "since", ensure_utc_datetime(self.since, "since"))
        for value in (self.unit_rate, self.allowance_multiplier, self.multiplier):
            nonnegative(value)
        if not self.sku or not self.multiplier:
            raise ValueError("SKU e multiplicador de preço devem ser válidos.")


@dataclass(frozen=True, slots=True)
class PricingCatalog:
    version: str
    rates: tuple[Rate, ...]

    def __post_init__(self):
        rates = tuple(sorted(self.rates, key=lambda r: r.since, reverse=True))
        if not self.version.strip() or len({(r.sku, r.since) for r in rates}) != len(rates):
            raise ValueError("Versão ausente ou vigência duplicada por SKU.")
        object.__setattr__(self, "rates", rates)

    def lookup(self, sku: str, at: datetime) -> Rate | None:
        at = ensure_utc_datetime(at, "at")
        return next((r for r in self.rates if r.sku == sku and r.since <= at), None)


def _github_rates():
    for year, prices in [(2025, ("0.008", "0.016", "0.080")), (2026, ("0.006", "0.010", "0.062"))]:
        at = datetime(year, 1, 1, tzinfo=UTC)
        for sku, price, weight in zip(("ubuntu", "windows", "macos"), prices, (1, 2, 10)):
            yield Rate(
                sku, at, Decimal(price), Decimal(weight), source=HISTORY if year == 2025 else SOURCE
            )
    for sku, price in (("ubuntu-slim", "0.002"), ("ubuntu-arm", "0.005"), ("windows-arm", "0.010")):
        yield Rate(sku, at, Decimal(price), Decimal(2 if sku == "windows-arm" else 1))
    # Larger runners não descontam a franquia legada em minutos. Milésimos de USD.
    larger = {
        "macos_l": 77,
        "macos_xl": 102,
        "linux_4_core_gpu": 52,
        "windows_4_core_gpu": 102,
        "linux_2_core_advanced": 6,
    }
    for os, suffix, prices in (
        ("linux", "", [12, 22, 42, 82, 162, 252]),
        ("windows", "", [22, 42, 82, 162, 322, 552]),
        ("linux", "_arm", [5, 8, 14, 26, 50, 98]),
        ("windows", "_arm", [8, 14, 26, 50, 98, 194]),
    ):
        cores = (2, 4, 8, 16, 32, 64) if suffix else (4, 8, 16, 32, 64, 96)
        for count, price in zip(cores, prices, strict=True):
            larger[f"{os}_{count}_core{suffix}"] = price
    for sku, price in larger.items():
        yield Rate(sku, at, Decimal(price).scaleb(-3), Decimal(0))


GITHUB_CATALOG = PricingCatalog("github-actions-2026.01-v1", tuple(_github_rates()))
