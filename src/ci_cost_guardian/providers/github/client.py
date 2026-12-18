"""Transporte GET restrito a api.github.com. Não segue redirecionamentos."""

import json
import os
import re
import subprocess
from datetime import UTC, datetime
from decimal import Decimal
from email.utils import parsedate_to_datetime
from http.client import HTTPException
from time import sleep
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ci_cost_guardian.i18n import tr

from ..base import (
    FetchMetadata,
    ProviderAuthError,
    ProviderPermissionError,
    ProviderRateLimitError,
    ProviderUnavailableError,
    RateLimitInfo,
)


def resolve_github_token(explicit_token: str | None = None) -> tuple[str | None, str]:
    """Resolve credentials in memory. Never include subprocess output in diagnostics."""
    if explicit_token is not None:
        return explicit_token, "explicit"
    for name in ("GITHUB_TOKEN", "GH_TOKEN"):
        if value := os.getenv(name):
            return value, f"env:{name}"
    try:
        result = subprocess.run(
            ["gh", "auth", "token"], capture_output=True, text=True, timeout=3, check=False
        )
    except (OSError, subprocess.TimeoutExpired, UnicodeError):
        pass
    else:
        if result.returncode == 0:
            token = result.stdout.rstrip("\r\n")
            if re.fullmatch(r"[!-~]+", token):
                return token, "gh_cli"
    return None, "unauthenticated"


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def identifier(value):
    if (
        not isinstance(value, str)
        or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", value)
        or value in {".", ".."}
    ):
        raise ValueError(tr("Invalid GitHub identifier.", "Identificador GitHub inválido."))
    return value


def _int(value):
    try:
        return int(value)
    except (ValueError, TypeError):
        return None


def _invalid_constant(value):
    raise ValueError(tr("Invalid JSON number.", "Número JSON inválido."))


def _limits(headers):
    now = datetime.now(UTC)
    retry = headers.get("retry-after")
    delay = _int(retry)
    if delay is None and retry:
        try:
            delay = int((parsedate_to_datetime(retry) - now).total_seconds()) + 1
        except (ValueError, TypeError, OverflowError):
            delay = 60
    try:
        reset = datetime.fromtimestamp(int(headers["x-ratelimit-reset"]), UTC)
    except (KeyError, ValueError, OverflowError, OSError):
        reset = None
    return RateLimitInfo(
        _int(headers.get("x-ratelimit-limit")),
        _int(headers.get("x-ratelimit-remaining")),
        reset,
        max(delay, 0) if delay is not None else None,
    )


class Client:
    """Restricted GET transport. Only the credential source is public."""

    def __init__(self, token=None, *, opener=None, timeout=15, max_requests=500):
        self._token, self.auth_source = resolve_github_token(token)
        self._open = opener or build_opener(_NoRedirect()).open
        self.timeout = timeout
        self.remaining_requests = max_requests
        self.blocked = None
        self.limit = None

    def get(self, path, params):
        if not path.startswith("/") or path.startswith("//"):
            raise ValueError(tr("Invalid path.", "Caminho inválido."))
        if self._token is not None and (
            not isinstance(self._token, str) or not re.fullmatch(r"[!-~]+", self._token)
        ):
            raise ProviderAuthError(
                tr("Invalid GitHub credential.", "Credencial do GitHub inválida.")
            )
        req = Request(
            "https://api.github.com" + path + "?" + urlencode(params),
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": "ci-cost-guardian",
                "X-GitHub-Api-Version": "2026-03-10",
            },
        )
        if self._token is not None:
            req.add_unredirected_header("Authorization", "Bearer " + self._token)
        for attempt in range(2):
            if self.blocked:
                raise ProviderRateLimitError(
                    tr(
                        "Collection paused due to rate limiting.",
                        "Coleta suspensa por limite de requisições.",
                    ),
                    self.blocked,
                )
            if self.remaining_requests <= 0:
                raise ProviderUnavailableError(
                    tr("Request budget exhausted.", "Orçamento de requisições esgotado.")
                )
            self.remaining_requests -= 1
            try:
                with self._open(req, timeout=self.timeout) as response:
                    status = response.status
                    headers = response.headers
                    body = response.read(16 * 1024 * 1024 + 1) if status == 200 else b""
            except HTTPError as exc:
                status, headers, body = exc.code, exc.headers or {}, b""
                exc.close()
            except (OSError, HTTPException):
                if not attempt:
                    sleep(0.2)
                    continue
                raise ProviderUnavailableError(
                    tr("GitHub transport error.", "Falha de transporte GitHub.")
                ) from None
            headers = {k.lower(): v for k, v in headers.items()}
            self.limit = _limits(headers)
            delay = self.limit.retry_after_seconds
            if self.limit.remaining == 0 or status == 429 or delay is not None:
                reset = self.limit.reset_at
                wait = (
                    int((reset - datetime.now(UTC)).total_seconds()) + 1
                    if reset and self.limit.remaining == 0
                    else 0
                )
                self.blocked = max(delay or 0, wait, 1) if delay is not None or wait > 0 else 60
            if self._token is None and status in (401, 403, 404) and not self.blocked:
                error = ProviderAuthError if status == 401 else ProviderPermissionError
                raise error(
                    tr(
                        f"HTTP {status}. Public repositories allow anonymous access (60 requests/hour). "
                        "For private repositories or Billing, set GITHUB_TOKEN or run gh auth login with read access.",
                        f"HTTP {status}. Repositórios públicos permitem acesso anônimo (60 requisições/hora). "
                        "Para repositórios privados ou faturamento, use GITHUB_TOKEN ou gh auth login com acesso de leitura.",
                    )
                )
            if status == 401:
                raise ProviderAuthError(
                    tr("HTTP 401. Credentials rejected.", "HTTP 401. Credencial rejeitada.")
                )
            if status != 200 and self.blocked:
                raise ProviderRateLimitError(
                    tr(
                        f"HTTP {status}. Collection stopped.",
                        f"HTTP {status}. Coleta interrompida.",
                    ),
                    self.blocked,
                )
            if status == 403 or (status == 404 and path.endswith("/settings/billing/usage")):
                raise ProviderPermissionError(
                    tr(
                        f"HTTP {status}. Access denied or unavailable.",
                        f"HTTP {status}. Acesso negado ou indisponível.",
                    )
                )
            if status >= 500 and not attempt:
                sleep(0.2)
                continue
            if status != 200:
                raise ProviderUnavailableError(
                    tr(
                        f"HTTP {status}. Resource unavailable.",
                        f"HTTP {status}. Recurso indisponível.",
                    )
                )
            if len(body) > 16 * 1024 * 1024:
                raise ProviderUnavailableError(
                    tr("Response exceeded 16 MiB.", "Resposta excedeu 16 MiB.")
                )
            try:
                obj = json.loads(body, parse_float=Decimal, parse_constant=_invalid_constant)
                if not isinstance(obj, dict):
                    raise TypeError
            except (ValueError, TypeError, RecursionError, ArithmeticError):
                raise ProviderUnavailableError(
                    tr("Invalid JSON response.", "Resposta JSON inválida.")
                ) from None
            return obj, 'rel="next"' in headers.get("link", "")


class Collection:
    def __init__(self, client):
        self.client = client
        self.refs = []
        self.truncated = False
        self.pages = 0

    def get(self, path, **params):
        self.refs.append(path + "?" + urlencode(params))
        result = self.client.get(path, params)
        self.pages += 1
        return result

    def rows(self, path, key, cap, **params):
        if not 1 <= cap <= 100:
            raise ValueError(
                tr("max_pages must be between 1 and 100.", "max_pages fora de 1..100.")
            )
        seen = 0
        for page in range(1, cap + 1):
            query = (
                params
                if key == "usageItems" and page == 1
                else {**params, "page": page, "per_page": 100}
            )
            obj, more = self.get(path, **query)
            rows = obj.get(key)
            if not isinstance(rows, list):
                raise ProviderUnavailableError(
                    tr(f"Missing list in response: {key}.", f"Resposta sem lista {key}.")
                )
            seen += len(rows)
            count = _int(obj.get("total_count"))
            more = more or (count is not None and seen < count)
            for row in rows:
                if isinstance(row, dict):
                    yield row
                else:
                    self.truncated = True
            if not more:
                return
            if not rows:
                break
        self.truncated = True

    def metadata(self):
        return FetchMetadata(
            datetime.now(UTC), self.pages, self.truncated, self.client.limit, tuple(self.refs)
        )
