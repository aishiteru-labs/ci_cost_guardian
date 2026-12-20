"""In-process OAuth, queue, Git blobs, Vault boundary and report API. No sockets."""

import base64
import json
from io import BytesIO
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import pytest
from test_v4_finance import fixtures

from ci_cost_guardian.online import api, auth, database, worker
from ci_cost_guardian.providers.base import ProviderPermissionError

SITE = "https://ccg.example.org"
SECRET = "fixture-confidential-token"
CIPHER = "vault:v1:YWJj"


@pytest.fixture(autouse=True)
def settings(tmp_path, monkeypatch):
    tmp_path.chmod(0o700)
    for key, value in {
        "CCG_OWNER_ID": "12",
        "CCG_ORIGIN": SITE,
        "CCG_CLIENT_ID": "public-id",
        "CCG_CLIENT_SECRET": "private-fixture",
        "CCG_DB": str(tmp_path / "data.sqlite"),
        "CCG_VAULT_URL": "https://vault.example.org",
        "CCG_VAULT_TOKEN": "restricted-fixture",
    }.items():
        monkeypatch.setenv(key, value)
    with patch(
        "urllib.request.OpenerDirector.open", side_effect=AssertionError("Network forbidden")
    ):
        yield


def request(path, cookie="", query="", form=None, origin=SITE):
    data = (form or "").encode()
    env = {
        "PATH_INFO": path,
        "HTTP_HOST": "ccg.example.org",
        "QUERY_STRING": query,
        "HTTP_COOKIE": cookie,
        "HTTP_ORIGIN": origin,
        "CONTENT_TYPE": "application/x-www-form-urlencoded",
        "wsgi.input": BytesIO(data),
        "CONTENT_LENGTH": str(len(data)),
        "REQUEST_METHOD": "GET" if form is None else "POST",
    }
    results = []
    body = b"".join(
        api.application(env, lambda status, headers: results.extend((status, dict(headers))))
    ).decode()
    assert all(
        s not in body + str(results)
        for s in [SECRET, CIPHER, "restricted-fixture", "private-fixture"]
    )
    return int(results[0].split()[0]), results[1], body


def begin():
    status, headers, _ = request("/login")
    assert status == 303 and "HttpOnly" in headers["Set-Cookie"]
    query = parse_qs(urlsplit(headers["Location"]).query)
    assert query["code_challenge_method"] == ["S256"]
    return headers["Set-Cookie"].split(";")[0], "state=" + query["state"][0] + "&code=valid"


def login():
    pending, query = begin()
    with (
        patch.object(
            auth, "_post", side_effect=[{"access_token": SECRET}, {"data": {"ciphertext": CIPHER}}]
        ) as post,
        patch.object(auth.Client, "get", return_value=({"id": 12}, False)),
    ):
        status, headers, _ = request("/callback", pending, query)
        assert status == 303
        assert "code_verifier=" in post.call_args_list[0].args[1].decode()
        assert post.call_args_list[1].args[0].endswith("/v1/transit/encrypt/ccg")
        assert request("/callback", pending, query)[0] == 403
    return headers["Set-Cookie"].split(";")[0]


def test_access_and_csrf():
    assert request("/api/reports")[0] == 403
    assert "Conectar GitHub" in request("/", query="lang=pt-BR")[2]
    pending, query = begin()
    assert request("/callback", pending, "state=wrong&code=x")[0] == 403
    assert request("/callback", pending, query)[0] == 403
    pending, query = begin()
    with (
        patch.object(auth, "_post", return_value={"access_token": SECRET}),
        patch.object(auth.Client, "get", return_value=({"id": 44}, False)),
    ):
        assert request("/callback", pending, query)[0] == 403
    cookie = login()
    assert request("/collect", cookie, form="repo=a/b", origin="https://other.example")[0] == 403
    assert request("/collect", cookie, form="repo=../bad")[0] == 403
    assert request("/collect", cookie, form="repo=a/b;echo")[0] == 403
    assert request("/logout", cookie, form="")[0] == 303
    assert request("/api/reports", cookie)[0] == 403


def test_collect_through_dashboard(tmp_path, capsys, caplog):
    cookie = login()
    assert request("/collect", cookie, form="repo=org/repo")[0] == 303
    with database.connect() as db:
        assert db.execute("SELECT cipher FROM sessions").fetchone()[0] == CIPHER
    content = b"on: pull_request\njobs:\n  unit:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo hi\n"
    tree = {
        "tree": [
            {
                "path": ".github/workflows/test.yml",
                "type": "blob",
                "mode": "100644",
                "sha": "a" * 40,
                "size": len(content),
            }
        ],
        "sha": "b" * 40,
    }
    replies = [
        ({"full_name": "org/repo", "private": True}, False),
        (tree, False),
        ({"content": base64.b64encode(content).decode()}, False),
    ]
    with (
        patch.object(
            auth, "_vault", return_value={"plaintext": base64.b64encode(SECRET.encode()).decode()}
        ),
        patch.object(worker, "GitHubActionsProvider") as factory,
    ):
        provider = factory.return_value
        provider.client.auth_source = "explicit"
        provider.client.get.side_effect = replies
        provider.fetch_workflow_usage.side_effect = lambda o, r, p, **kw: fixtures(p)[0]
        provider.fetch_billing_usage.side_effect = lambda s, a, p: fixtures(p)[1]
        assert worker.run_one() and not worker.run_one()
        factory.assert_called_once_with(SECRET)
    status, _, body = request("/api/reports", cookie)
    assert status == 200
    doc = json.loads(body)
    assert doc["jobs"][0]["state"] == "done"
    report = doc["jobs"][0]["report"]
    assert report["analysis"]["findings"]["CCG003"] == 1
    assert report["billing_status"] == "BILLED" and doc["history"]
    assert "RECONCILED" in request("/", cookie)[2]
    with database.connect() as db:
        assert db.execute("SELECT count(*) FROM billing").fetchone()[0] == 90
    assert SECRET.encode() not in (tmp_path / "data.sqlite").read_bytes()
    assert SECRET not in caplog.text + str(capsys.readouterr())


def test_service_errors_are_opaque(capsys, caplog):
    cookie = login()
    assert request("/collect", cookie, form="repo=org/repo")[0] == 303
    with patch.object(worker, "collect", side_effect=ProviderPermissionError(SECRET)):
        assert worker.run_one()
    assert json.loads(request("/api/reports", cookie)[2])["jobs"][0]["state"] == "failed"
    pending, query = begin()
    with patch.object(auth, "exchange", side_effect=RuntimeError(SECRET)):
        assert request("/callback", pending, query)[0] == 503
    assert SECRET not in caplog.text + str(capsys.readouterr())


def test_no_cleartext_fallback():
    with (
        patch.object(auth, "_vault", return_value={"ciphertext": SECRET}),
        pytest.raises(PermissionError),
    ):
        auth.seal(SECRET)
    with pytest.raises(ValueError):
        auth.origin("http://vault.example.org")


def test_database_cannot_be_reassigned(monkeypatch):
    cookie = login()
    monkeypatch.setenv("CCG_OWNER_ID", "13")
    assert request("/api/reports", cookie)[0] == 403
