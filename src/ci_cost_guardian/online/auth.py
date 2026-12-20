"""Server-side GitHub App user authorization with PKCE and Vault Transit."""

import base64
import hashlib
import json
import os
import re
import secrets
from urllib.parse import urlencode
from urllib.request import Request, build_opener

from ..providers.github.client import Client, _NoRedirect


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def origin(value):
    if not re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?", value):
        raise ValueError("Expected an HTTPS origin")
    return value


def _post(url, data, headers):
    req = Request(url, data=data, headers={"Accept": "application/json", **headers})
    with build_opener(_NoRedirect()).open(req, timeout=12) as response:
        if response.status != 200:
            raise PermissionError
        return json.loads(response.read(65536))


def _vault(operation, payload):
    host = origin(os.environ["CCG_VAULT_URL"])
    body = json.dumps(payload).encode()
    return _post(
        host + "/v1/transit/" + operation + "/ccg",
        body,
        {"X-Vault-Token": os.environ["CCG_VAULT_TOKEN"], "Content-Type": "application/json"},
    )["data"]


def seal(token):
    data = _vault("encrypt", {"plaintext": base64.b64encode(token.encode()).decode()})
    if not re.fullmatch(r"vault:v[0-9]+:[a-zA-Z0-9+/=]+", data["ciphertext"]):
        raise PermissionError
    return data["ciphertext"]


def unseal(cipher):
    raw = _vault("decrypt", {"ciphertext": cipher})["plaintext"]
    token = base64.b64decode(raw, validate=True).decode()
    if not re.fullmatch("[!-~]+", token):
        raise PermissionError
    return token


def start(site):
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    return (
        state,
        verifier,
        "https://github.com/login/oauth/authorize?"
        + urlencode(
            {
                "client_id": os.environ["CCG_CLIENT_ID"],
                "redirect_uri": site + "/callback",
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        ),
    )


def exchange(site, code, verifier):
    """Return ciphertext only after establishing the authenticated numeric identity."""
    if not code or len(code) > 512:
        raise PermissionError
    body = urlencode(
        {
            "client_id": os.environ["CCG_CLIENT_ID"],
            "client_secret": os.environ["CCG_CLIENT_SECRET"],
            "redirect_uri": site + "/callback",
            "code": code,
            "code_verifier": verifier,
        }
    ).encode()
    token = _post("https://github.com/login/oauth/access_token", body, {}).get("access_token")
    if not token or not re.fullmatch("[!-~]+", token):
        raise PermissionError
    user, _ = Client(token).get("/user", {})
    if type(user.get("id")) is not int or str(user["id"]) != os.environ["CCG_OWNER_ID"]:
        raise PermissionError
    return seal(token)
