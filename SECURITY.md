# Security Policy

## Scope

CI Cost Guardian runs locally in read-only mode over `.github/workflows/*.yml` files using `yaml.SafeLoader` and does not transmit repository data to external servers.

## Reporting a Vulnerability

If you discover a security issue (such as unsafe YAML parsing, path traversal, or command injection), please report it privately to the maintainers via GitHub Security Advisories instead of opening a public issue.
