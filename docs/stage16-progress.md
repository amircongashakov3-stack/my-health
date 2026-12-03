# Stage 16 — progress checkpoint

Baseline: 720 tests (76 Stage 4). Backup: `backups/db-before-stage16.sqlite3` (integrity ok).

## Done
- Dependencies added: cryptography 46.0.7 (Fernet), qrcode 8.2 (local SVG QR).
- MFA: models (accounts 0006), apps/accounts/mfa.py, mfa_views, MFAMiddleware (all routes incl. API, /admin/),
  login flow (pending session), Stage 15 test helper uses real MFA (apps/accounts/testing.py).
- Login throttling (apps/accounts/throttle.py, per HMAC(email) and IP), generic message.
- Security headers middleware (apps/core/security.py), HSTS default in production, env DB config.
- Moderation icon fix (admin.css).
- Export permission: FamilyAccess.can_export (family 0002), enforced in analytics web+API; UI toggle; API field.
- AuditLog actions (core 0014).
- CSV injection hardening (whitespace/control/full-width; numbers preserved) — Stage 13 test updated accordingly.
- Avatar sanitising (EXIF/GPS stripped, 1024 px, pixel-bomb limit). Inactive-account sessions flushed (no revival).
- Django Admin: is_active/is_staff/is_superuser/groups read-only. prune_audit_log command (dry-run default, min 365 d).
- Tests: apps/accounts/tests_security.py (19). Full regression: 739 run, 1 fail fixed (CSV numeric policy).
- NEXT: performance bench, translations, AI/notification checks, docs, browser check.

- Audit indexes (core 0015), perf bench (docs/performance-audit.md), translations ru/tg 100 % (3317).
- Browser: MFA enrollment/admin redirect, CSP with maps/charts, 375 px — OK. Temp users removed.
- Docs: security-audit.md, performance-audit.md, production-readiness.md, README, .env.example.

## Status
Complete — pending acceptance. Tests: 739 OK (720 + 19), Stage 4: 76 OK.
