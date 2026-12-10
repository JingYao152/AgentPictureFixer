# Security Policy

## Supported Versions

Only the latest `main` branch is actively supported with security updates.

## Reporting a Vulnerability

Please **do not** open a public GitHub issue for security vulnerabilities.

Instead, report security issues privately using **GitHub Security Advisories** (via the **Security** tab → **Report a vulnerability** on this repository) or by contacting the maintainer directly.

Please include:
- A description of the vulnerability and its potential impact
- Steps to reproduce or a minimal proof of concept
- Any suggested remediation, if available

We will acknowledge receipt within 72 hours and work with you on a coordinated fix and disclosure.

## Credential & BYOK Hygiene

- Never commit `.env` files, API keys, PAT tokens, or `SECRET_KEY` values.
- In production (`ENV=production`), set a strong random `SECRET_KEY` (`openssl rand -hex 32`) and keep `DEMO_LOGIN_ENABLED=false`.
- BYOK provider credentials are encrypted at rest using Fernet (`SECRET_KEY`-derived); rotating or losing `SECRET_KEY` invalidates stored BYOK keys.
