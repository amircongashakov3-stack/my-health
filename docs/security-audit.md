# Stage 16 — Security audit (Stages 1–15)

Method: code review of models, views, forms, middleware, services, templates, JS and APIs; pattern
searches (raw SQL, `|safe`/`mark_safe`, redirects, outbound HTTP, file responses); automated attack
tests (`apps/accounts/tests_security.py`, `apps/platform_admin/tests.py`, earlier stage suites); a URL
inventory test that requests EVERY route anonymously; `manage.py check --deploy` in a production-like
environment. All tests run with outbound network blocked. No claims of GDPR/HIPAA/clinical compliance.

## Findings and fixes

| # | Severity | Finding | Fix | Test |
|---|---|---|---|---|
| 1 | **High** | No brute-force protection on sign-in (unlimited password guesses). | `apps/accounts/throttle.py`: ≤5 failures per account (HMAC of e-mail, no e-mail stored) and ≤20 per IP in 15 min; checked before the password, generic message; `login_throttled` audited. | `LoginHardeningTests` |
| 2 | **High** | Administrators had no second factor; Django Admin `/admin/login/` was a second password-only entry point. | TOTP MFA (below); `MFAMiddleware` enforces it on every route incl. REST API and `/admin/`; privileged accounts must enrol and re-verify every 8 h for admin routes. | `AdminMfaEnforcementTests`, `test_django_admin_login_cannot_skip_mfa` |
| 3 | **High** | Django Admin allowed superusers to change `is_superuser`, `is_staff`, `is_active` and groups without reason, password confirmation or rank rules (bypassing Stage 15 controls). | Those fields are read-only in Django Admin; changes only through `/management/`. | `test_django_admin_cannot_change_roles_or_status` |
| 4 | **Medium** | Delegated family roles (editor/caregiver/viewer) could export medical PDF/CSV for a family profile without a separate permission. | `FamilyAccess.can_export` (default False — existing grants gain nothing); owner always may; owner/guardian (or the adult) grants/revokes; checked right before generation on web + API; audited (`export_permission`, `export_denied`). | `test_family_export_permission` |
| 5 | **Medium** | Profile photos kept EXIF metadata (incl. possible GPS location) and were stored under public `/media/`. | Re-encoded on upload (web + API): metadata dropped, rotation applied, ≤1024 px, pixel-bomb limit 40 MP. | `test_avatar_metadata_stripped_and_bombs_refused` |
| 6 | **Medium** | A session of a deactivated account came back to life if the account was later reactivated outside the suspension service. | Sessions whose user is inactive are flushed on the first request. | `test_session_fixation_and_suspension` |
| 7 | **Medium** | CSV formula protection missed leading spaces/control characters and full-width variants (`＝`, `－`), and wrongly altered negative numbers. | New `csv_export.safe`: skips whitespace/control chars, normalises Unicode, keeps plain numbers. Stage 13 test updated to this policy. | `test_csv_injection_variants`, `ReportTests.test_csv_exports` |
| 8 | **Medium** | No Content-Security-Policy / Permissions-Policy; private pages had no `no-store` caching. | `apps/core/security.py`: strict CSP (`script-src 'self' https://unpkg.com` for SRI-pinned Leaflet only, no inline scripts), Permissions-Policy, CORP, `Cache-Control: private, no-store` for signed-in pages and API. | `test_security_headers` |
| 9 | **Low** | Production HSTS defaulted to 0. | Defaults to 1 year with subdomains when `DEBUG` is off; preload opt-in; `SECURE_PROXY_SSL_HEADER` only with `DJANGO_BEHIND_TLS_PROXY`. | `check --deploy` |
| 10 | **Low** | Active admin menu icon invisible (blue on blue), e.g. "Moderation". | CSS fix. | browser |
| 11 | Low | Audit log had no retention mechanism. | `manage.py prune_audit_log` (dry run by default, `--confirm`, minimum 365 days, audited). Nothing deleted automatically. | `test_audit_retention_requires_confirmation` |

No Critical findings. Confirmed sound (tested, not changed): no raw SQL except `SELECT 1` health check;
no inline `<script>`; `|safe` only on developer help texts (translations cannot add markup —
`i18n_build` rejects it) and the locally generated QR SVG; every redirect target validated
(`url_has_allowed_host_and_scheme` / `/app/` prefix); outbound HTTP only to the configured Overpass
endpoint from an operator command (no user-controlled URLs → no SSRF); private files served only
after owner/family checks with `nosniff` and safe filenames; uploads sniffed by magic bytes, size,
dimensions and PDF page limits; CSRF on all POST/PATCH; PUT refused; every non-public URL refuses
anonymous users (inventory test).

## MFA (implemented)

TOTP (RFC 6238 SHA-1/30 s/6 digits, ±1 step), compatible with standard authenticator apps. Secrets
encrypted with Fernet (`cryptography`) using **`MFA_ENCRYPTION_KEYS`** (MultiFernet: first key encrypts,
all decrypt; `mfa.rotate_all()` re-encrypts); production refuses to start without the key; development
derives a key from the development `SECRET_KEY`. QR rendered locally as SVG (`qrcode`). 10 recovery
codes, SHA-256 hashes only, shown once, single use. Replay protection by atomic `last_step` update;
5 wrong codes / 15 min lock; session key rotated after verification; other sessions revoked after
enabling, disabling or renewing codes; disabling/renewing needs password + current code. Pending
logins stay anonymous until the second factor. Never logged: secrets, codes.
**Existing administrators:** on their next visit to `/management/` or `/admin/` they are sent to
`/accounts/mfa/setup/` (no bypass). **Lost device:** use a recovery code; if all are lost, an operator
must remove the `accounts_mfadevice` row for that account from a server shell after verifying the
person's identity out of band (documented procedure, no web bypass).

## Stage 15 deferred audit — results

All 7 roles re-verified (permission matrix test per role, pages + API); multiple roles combine as the
union of capabilities; assignment requires `caps(role) ⊆ caps(actor)`, Administrator/Super Admin only by
a superuser, no self-change, provider accounts excluded; last-active-superuser protected (also under
a simulated concurrent deactivation); password confirmation + reason on sensitive actions; feature
flags limited to optional modules; DEMO never verified; internal ticket notes never reach users;
review text never edited; AI and notification monitoring show metadata only; audit export filtered and
formula-safe. New in Stage 16: MFA + 8-hour re-verification for all admin routes, and Django Admin can no
longer alter roles/status. Direct `user_permissions` assignment is not exposed anywhere in the UI;
group membership changes only via `set_roles`.

## Medical privacy, family and AI

Administrative roles never open medical records (tested on every admin page and API with synthetic
values and a child's allergy text). Family access revocation is immediate (re-checked per request);
admins cannot switch into family profiles. AI: consent gates, minimal context, mocks only, urgent
guidance from the deterministic safety layer independent of AI availability in en/ru/tg (Stage 11/14
tests), outputs validated, nothing raw logged; Tajik answers always carry the treatment warning.
Notifications: browser/e-mail previews generic by default (Stage 12), suspended/revoked recipients
skipped by the scheduler.

## Remaining limitations / not done

* Medical records and private files are **not encrypted at rest** (SQLite file, `private_media/`) —
  requires disk/volume encryption or a database-level solution in production (see production-readiness).
* No malware scanning of uploads (by design no external scanners); production should add a local
  scanner (e.g. ClamAV) before files are opened by OCR.
* Audit log is not tamper-evident (no hash chain); anyone with DB access can alter it.
* Registration reveals whether an e-mail is already registered (inherent to the form; rate limiting
  of registration is not implemented).
* Dependency advisories: no online advisory database was queried (no `pip-audit` offline); versions are
  current releases as installed (Django 5.2.19, DRF 3.18.3, Pillow 13.0.0, cryptography 46.0.7,
  pypdfium2 5.15.2, reportlab 4.5.1, qrcode 8.2, anthropic 2.14.0, polib 1.2.0). Run `pip-audit` in CI.
* `style-src 'unsafe-inline'` is required by inline style attributes (chart bars, QR box).
* Leaflet is loaded from unpkg.com (SRI-pinned); self-hosting it would allow `script-src 'self'` only.

## Stage 17.1 — Sleep & Recovery additions

- **Namespaces.** `sleep` and `sleep_api` are registered in `MEDICAL_NAMESPACES`. Caregivers may write;
  viewers are read-only; only owners and editors may delete.
- **Data isolation.** Every query is filtered by the open profile, so another profile's ID returns 404. The
  API and web views are tested.
- **Request protections.** CSRF is enforced, PUT is refused, `no-store` caching is set, and suspended accounts
  lose access.
- **Exports.** CSV and PDF go through `can_export`, the export rate limit and the audit log. CSV notes are
  formula-protected. Notes are never in the PDF/report and never in the audit log, which records only the
  record ID and type.
- **Admin access.** Sleep models are not registered in Django Admin, and administrative roles cannot read
  sleep data (tested).
- **XSS.** Notes are auto-escaped (tested with a `<script>` payload). Chart text is set with `textContent`.
- **External services.** No AI and no outbound calls. Reminder previews are generic.
- **Bug fixed during this stage.** A duration across a DST change was computed by wall clock, because both
  datetimes shared a tzinfo. Durations are now always calculated in UTC.
