# Stage 16 — Performance audit

Environment: Apple M4, 10 cores, 16 GB RAM, macOS; Python 3.13; Django 5.2 dev test client (no HTTP
server, no network); SQLite file copy of the working database (isolated, in the scratchpad).
Dataset: +1,000 synthetic accounts, 1 account with 10,000 blood-pressure readings, 1 superuser; second
run additionally +100,000 synthetic audit events. Median of 5 requests after one warm-up; single client
(no concurrency). These are local SQLite numbers — **not** production capacity.

| Endpoint | Run 1 ms | Run 2* ms | Queries |
|---|---|---|---|
| /app/ (dashboard) | 62.2 | 55.8 | 34 |
| /app/my-health/measurements/ (10k rows, paginated) | 51.5 | 46.5 | 11 |
| /api/v1/health/measurements/ | 13.3 | 12.6 | 5 |
| /app/analytics/blood-pressure/ | 48.5 | 47.5 | 14 |
| /app/notifications/ | 28.6 | 28.9 | 14 |
| /app/lab-reports/ | 19.5 | 19.4 | 10 |
| /app/pharmacies/ | 20.3 | 20.2 | 12 |
| /management/ | 52.2 | 89.3 | 32 |
| /management/users/ (1,000+ users, paginated) | 29.7 | 30.0 | 11 |
| /management/analytics/ | 50.6 | 50.3 | 37 |
| /management/audit/ (paginated) | 31.4 | 62.3 | 8 |

\* Run 2 = after Stage 16 changes (MFA check + security headers on every request) **and** with
100,000 extra audit events, so admin pages are not directly comparable. Peak Python memory during
the run: 4.7 MB (tracemalloc).

Query counts are bounded (independent of row counts: pagination + `select_related`/`prefetch_related`,
verified in Stage 15 tests: users list < 25 queries for 30+ users).

## Optimisation applied

Sign-in throttling and MFA lock checks run on every login attempt and filter the audit log by
action/user/IP within 15 minutes. Composite indexes added (`core 0015`): `(action, created_at)`,
`(user, action, created_at)`, `(action, ip_address, created_at)`.
`login_blocked()` with 100,072 audit rows: **14.31 ms → 9.34 ms** (median of 20); `mfa.failures()`
0.13 ms. SQLite busy timeout set to 20 s to reduce "database is locked" errors under concurrent writes.

## Observations (not changed — low value / risk)

* Dashboard: 8 small per-kind "latest measurement" queries and a few repeated medication/dose queries
  (constant count, indexed). /management/ repeats 2 count queries for header indicators.
* SQLite serialises writes: concurrent notification runs rely on atomic conditional updates (Stage 12).
  PostgreSQL (Stage 17) removes the single-writer limit.
* Frontend: no frameworks; local CSS/JS only; Leaflet loaded only on map pages; charts are local
  SVG/JS; notification polling unchanged (Stage 12 interval). Static compression/caching belongs to the
  production web server.
