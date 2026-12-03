# Stage 17 — progress checkpoint

Baseline: 739 tests (76 Stage 4). No Docker/PostgreSQL/ClamAV/Nginx installed on this Mac.
Isolated PostgreSQL 16.2 from the `pgserver` PyPI wheel (scratchpad, 127.0.0.1:54329, trust auth, test only).

## Done
- psycopg 3.3.9 + gunicorn 23.0.0 added (requirements.txt); pip-audit 2.10.1 installed in .venv.
- Full suite on PostgreSQL (serial): 739 run — 1 SQLite-only test now skipped on PG, 10 errors caused by
  `close_old_connections()` in run_notifications (fixed: only in --loop mode). Re-run pending.
- Malware scanning: apps/core/malware.py (clamd INSTREAM, fail-closed), wired into check_upload + sanitize_avatar.
- Locks (apps/core/locks.py), scheduler overlap protection + loop retry (run_notifications).
- Backups: apps/core/backup.py (AES-256-GCM stream, separate keys), commands backup_create/restore/prune/verify_db.
- DB fingerprints (apps/core/dbverify.py). Health: /healthz /readyz, apps/core/health.py, health_report command.
- Request metrics middleware. Trusted proxy X-Real-IP (TRUSTED_PROXY_CIDRS) — fixes shared-IP throttling behind Nginx.
- Settings: DJANGO_PRODUCTION strict checks, *_FILE secrets, STATIC_ROOT/MEDIA_ROOT env, 500.html.
- Docker: Dockerfile, .dockerignore, compose.yaml, compose.prod.yaml, deploy/docker/entrypoint.sh,
  deploy/gunicorn.conf.py, deploy/nginx/*, deploy/systemd/*, deploy/scripts/sqlite_to_postgres.sh.
- Verified: synthetic SQLite (16.5k rows) -> PostgreSQL transfer: 87 tables / 17,846 records, all checksums match;
  sequences checked; new inserts work. Found + fixed: JSON fixtures truncate timestamps (use XML).
- Verified: PostgreSQL backup -> restore into new DB: 17,847 records, all checksums match; no plaintext in archive.
- Tests: apps/core/tests_infra.py (14).

- Gunicorn smoke test (production settings, PostgreSQL, port 8010, then stopped): HTTPS redirect, host rejection,
  HSTS/CSP/no-store, Secure+HttpOnly cookies, no direct private-file URL, upload refused when ClamAV unreachable.
- pip-audit: 7 advisories in cryptography 46.0.7 -> upgraded to 50.0.2 -> "No known vulnerabilities found".
- Fixed test-isolation issues: UserTimezoneMiddleware now resets the zone after each response; one Stage 4 test
  closes its response without closing the PostgreSQL connection (same guard as Django's test client).
- Admin System page: scheduler, backups, virus scanner, deliveries, request metrics. ru/tg 100 % (3325).
- Working DB: backup backups/db-before-stage17.sqlite3 (integrity ok), migration core 0016 applied.
- Docs: deployment.md, production-readiness.md, README, .env.example.
- Tests: SQLite 753 OK (739 + 14); PostgreSQL 753 OK (6 SQLite-only skipped); Stage 4 (prescriptions) 76 OK.

## Status
Complete — pending acceptance. Stage 18 not started.
