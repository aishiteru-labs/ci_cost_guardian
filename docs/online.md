# Self-hosted GitHub dashboard

The server in `online/api.py` is for **single-operator self-hosted deployments** behind an HTTPS reverse proxy with Vault Transit. Its `wsgiref.simple_server` listener binds to loopback at `127.0.0.1:8765`. It is not a multi-tenant SaaS server and cannot serve concurrent public traffic.

Use a dedicated service account and separate database for each operator. The dashboard requires a registered GitHub App, Python 3.11+, PyYAML and **SQLite >= 3.35** linked to Python. The OAuth callback uses `DELETE ... RETURNING *` to consume a pending login in one statement. The local CLI needs none of the online services.

## Configure the operator

1. Register a [GitHub App with user authorization](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-a-user-access-token-for-a-github-app) and install it only on the desired repositories. Set the callback to the external HTTPS origin followed by `/callback`. Request read-only Contents and Actions permissions plus metadata. For [organization Billing usage](https://docs.github.com/en/rest/billing/usage), review organization Administration read permission and the owner's account access. These permissions can expose sensitive data. Skip extra access if unnecessary. Access can vary by account and endpoint.
2. Provision a non-derived authenticated encryption key called `ccg` at the [Vault Transit](https://developer.hashicorp.com/vault/api-docs/secret/transit) mount `transit`. Permit the API identity to update only `transit/encrypt/ccg` and the worker identity to update only `transit/decrypt/ccg`. Use short-lived service credentials supplied by your secret manager. There is no plaintext fallback.
3. Create a private directory owned by the service user (mode 0700). Set the following environment variables on the server. Never put secrets in a repository, command arguments, proxy logs or frontend settings.

| Variable | Process | Value |
| --- | --- | --- |
| `CCG_DB` | Both | Absolute SQLite file path in the private directory |
| `CCG_OWNER_ID` | Both | Allowed numeric GitHub user ID, fixed for this database |
| `CCG_VAULT_URL` | Both | HTTPS Vault origin, without trailing slash |
| `CCG_VAULT_TOKEN` | Both | Separate Vault credentials for each process |
| `CCG_ORIGIN` | API | Public HTTPS origin without trailing slash |
| `CCG_CLIENT_ID`, `CCG_CLIENT_SECRET` | API | GitHub App OAuth client credentials |

## Start and connect

Run each process separately after installation.

```bash
python -m ci_cost_guardian.online.api
python -m ci_cost_guardian.online.worker
```

Keep the listener private. Terminate TLS at the proxy, preserve the public Host header, disable request query and body logging, limit login traffic and request sizes, and enforce timeouts. For a production deployment use an operator-managed WSGI host with `ci_cost_guardian.online.api:application`. Review access controls, backups and retention first.

Open the HTTPS site, select **Connect GitHub** and complete consent on GitHub. The server verifies the callback and the operator's numeric ID. Enter `owner/repo`, choose **Collect**, then refresh. Collection reads the previous 30 complete UTC days. It does not schedule recurring requests. The worker attempts static analysis from a bounded tree, reporting unavailable if it is truncated or exceeds its limits. Active sessions last one hour. Sign out to remove the local encrypted session. Revoke the grant in GitHub to revoke upstream access.

The dashboard and authenticated `GET /api/reports` show the latest twelve jobs. The API includes daily and monthly history. `POST /collect` accepts only URL-encoded `repo` from the configured origin. `POST /logout` removes the local session. SQLite stores reports and directly attributed Actions rows after logout. Restrict the database and set a retention policy. The dashboard never requests pasted credentials or writes workflows. The login flow, worker and Billing integration have local fixture coverage. Live end-to-end validation remains pending.
