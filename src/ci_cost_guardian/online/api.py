"""Loopback WSGI entry point for a single operator behind an HTTPS reverse proxy.

Requires SQLite >= 3.35 because the OAuth callback uses DELETE ... RETURNING *
to consume a pending login in one statement.
"""

import json
import os
import secrets
import time
from http.cookies import SimpleCookie
from urllib.parse import parse_qs
from wsgiref.simple_server import WSGIRequestHandler, make_server

from ..i18n import language
from ..ledger import history
from ..redaction import redact
from ..reporter import _to_json_compatible
from . import auth, dashboard, database
from .worker import repository

COOKIE = "__Host-ccg"


def _one(values, key):
    (value,) = values[key]
    return value


def _redirect(location, session=None, age=3600):
    headers = [("Location", location)]
    if session is not None:
        headers.append(
            (
                "Set-Cookie",
                f"{COOKIE}={session}; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age={age}",
            )
        )
    return "303 See Other", headers, b""


def _route(env):
    site = auth.origin(os.environ["CCG_ORIGIN"])
    path = env["PATH_INFO"]
    method = env["REQUEST_METHOD"]
    params = parse_qs(env.get("QUERY_STRING", ""), max_num_fields=10)
    lang = "pt-BR" if params.get("lang") == ["pt-BR"] else "en"
    if env.get("HTTP_HOST") != site[8:]:
        raise PermissionError
    cookies = SimpleCookie(env.get("HTTP_COOKIE", ""))
    sid = auth.digest(cookies[COOKIE].value if COOKIE in cookies else "")
    now = int(time.time())
    if method == "GET" and path == "/login":
        key = secrets.token_urlsafe(32)
        state, verifier, url = auth.start(site)
        with database.connect() as db:
            db.execute(
                "INSERT INTO pending VALUES(?,?,?,?)",
                (auth.digest(key), auth.digest(state), verifier, now + 300),
            )
        return _redirect(url, key, 300)
    if method == "GET" and path == "/callback":
        with database.connect() as db:
            row = db.execute(
                "DELETE FROM pending WHERE id=? AND expires>? RETURNING *", (sid, now)
            ).fetchone()
        if not row or not secrets.compare_digest(row["state"], auth.digest(_one(params, "state"))):
            raise PermissionError
        cipher = auth.exchange(site, _one(params, "code"), row["verifier"])
        key = secrets.token_urlsafe(32)
        with database.connect() as db:
            db.execute("INSERT INTO sessions VALUES(?,?,?)", (auth.digest(key), cipher, now + 3600))
        return _redirect("/", key)
    with database.connect() as db, language(lang):
        active = db.execute(
            "SELECT 1 FROM sessions WHERE id=? AND expires>?", (sid, now)
        ).fetchone()
        if method == "GET" and path == "/":
            page = dashboard.page(lang, database.recent(db) if active else None)
            return "200 OK", [("Content-Type", "text/html; charset=utf-8")], page.encode()
        if not active:
            raise PermissionError
        if method == "GET" and path == "/api/reports":
            jobs = database.recent(db)
            rows = history([j["report"] for j in reversed(jobs) if j["report"]])
            data = {"jobs": jobs, "history": _to_json_compatible(rows)}
            return (
                "200 OK",
                [("Content-Type", "application/json")],
                json.dumps(data, allow_nan=False).encode(),
            )
        if method == "POST" and env.get("HTTP_ORIGIN") == site:
            if path == "/logout":
                db.execute("DELETE FROM sessions WHERE id=?", (sid,))
                return _redirect("/", "", 0)
            if path == "/collect":
                length = int(env.get("CONTENT_LENGTH") or 0)
                if (
                    not 0 < length <= 1024
                    or env.get("CONTENT_TYPE", "").split(";")[0]
                    != "application/x-www-form-urlencoded"
                ):
                    raise ValueError
                form = parse_qs(env["wsgi.input"].read(length).decode(), max_num_fields=1)
                repo = repository(_one(form, "repo"))
                if redact(repo) != repo:
                    raise ValueError
                database.enqueue(db, sid, repo)
                return _redirect("/")
        raise PermissionError


def application(environ, start_response):
    try:
        status, headers, body = _route(environ)
    except (ValueError, KeyError, PermissionError):
        status, headers, body = "403 Forbidden", [], b"Request rejected."
    except Exception:  # noqa: BLE001 - prevent secret-bearing exceptions reaching WSGI logs
        status, headers, body = "503 Service Unavailable", [], b"Service unavailable."
    headers.extend(
        [
            ("Cache-Control", "no-store"),
            ("Referrer-Policy", "no-referrer"),
            ("X-Content-Type-Options", "nosniff"),
            (
                "Content-Security-Policy",
                "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
            ),
        ]
    )
    start_response(status, headers)
    return [body]


class Quiet(WSGIRequestHandler):
    def log_message(self, *args):
        """Never record callback queries, codes or cookies."""


def main():
    with make_server("127.0.0.1", 8765, application, handler_class=Quiet) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
