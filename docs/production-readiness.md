# Production readiness (Stage 16, updated in Stage 17)

Stage 17 status: infrastructure prepared and tested locally where tools allowed; **not deployed**.
Procedures: `docs/deployment.md`.

## Implemented in the code

* `DEBUG` off by default; `SECRET_KEY` and `MFA_ENCRYPTION_KEYS` required when `DEBUG` is off.
* HTTPS settings when `DEBUG` is off: secure cookies, SSL redirect, HSTS 1 year (+subdomains; preload
  opt-in), proxy header only with `DJANGO_BEHIND_TLS_PROXY=true`. `check --deploy` passes except W021
  (preload, intentional).
* CSP, Permissions-Policy, frame denial, nosniff, referrer policy, private `no-store` caching.
* MFA (TOTP) required for every privileged account on admin routes; optional for users.
* Sign-in throttling, session rotation, inactive-session flush, admin re-verification every 8 h.
* Environment-based database config (`DB_ENGINE=postgresql`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`,
  `DB_HOST`, `DB_PORT`, `DB_SSLMODE`, `DB_CONN_MAX_AGE`); SQLite stays the development default.
* Audit retention command (`prune_audit_log`, explicit `--confirm`, min. 365 days).

## Stage 17 — done in the repository

* PostgreSQL: driver (psycopg 3), env config, `*_FILE` secrets; full test suite run on PostgreSQL 16.2; verified
  SQLite → PostgreSQL transfer script (counts + checksums of every value).
* Gunicorn config, Dockerfile (non-root, read-only), compose stack (PostgreSQL, Nginx, scheduler, backup, ClamAV),
  Nginx HTTPS template, systemd units.
* Fail-closed ClamAV scanning of every upload; encrypted, verified backups and restore; scheduler service with
  overlap lock; `/healthz`, `/readyz`, `health_report`; trusted-proxy client IPs.

## Stage 17.1 — Sleep & Recovery

- Migrations: `sleep 0001` (new tables), `core 0017` and `notifications 0004`. The last two change choices
  only and are backward-compatible; no data is invented.
- Sleep reminders need the scheduler service running. They are not an alarm clock.
- Sleep notes are medical data. The encryption-at-rest requirement applies to them like the rest of the
  database.

## Still required before going live

| Area | Requirement |
|---|---|
| PostgreSQL | Install `psycopg`, migrate, run the full test suite against PostgreSQL (not yet verified: JSON queries, `icontains` collation, DecimalField precision, constraint names). Use a least-privilege DB user. |
| Server | Gunicorn (or uWSGI) behind Nginx/Caddy with TLS; `collectstatic`; never expose `private_media/`; serve `/media/` avatars only, or move avatars to private storage. |
| Secrets | Environment/secret manager for `DJANGO_SECRET_KEY`, `MFA_ENCRYPTION_KEYS`, DB password, AI and SMTP credentials; keys separated per purpose; never in the repository or `.env` on shared disks. |
| Key rotation | MFA: prepend a new key to `MFA_ENCRYPTION_KEYS`, run `mfa.rotate_all()`, then remove the old key. SECRET_KEY rotation ends sessions/reset links (use `SECRET_KEY_FALLBACKS`). |
| Encryption at rest | Medical records and documents are **not** application-encrypted. Use encrypted volumes (LUKS/FileVault/cloud KMS) for the DB, `private_media/` and backups; consider column/file encryption with a separate key and a tested migration + recovery plan. |
| Backups | Encrypted, off-site, with periodic restore tests; include `private_media/`; protect backup keys separately. |
| Scheduler | Configure cron/systemd timer for `run_notifications` (Stage 17). |
| Monitoring | Error monitoring without medical payloads; alerts for `login_throttled`, `mfa_failed`, `admin_denied` spikes. |
| Dependencies | `pip-audit`/advisory monitoring in CI; pin versions. |
| Uploads | Local malware scanning (e.g. ClamAV) before OCR; size limits also at the proxy. |
| Audit | Ship audit events to append-only external storage if tamper evidence is required; set `AUDIT_RETENTION_DAYS` per legal advice. |
| Incident response | Contact list, key revocation steps (rotate SECRET_KEY/MFA keys, revoke sessions), breach notification process. |
| Legal | Privacy policy, data retention policy, medical disclaimers reviewed by professionals; translations marked ⚠ in the glossary reviewed; no compliance claim without independent assessment. |
| AI / e-mail / push | Real credentials only after explicit approval; currently mocked / placeholder. |
