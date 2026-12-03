# Stage 17.1 — Sleep & Recovery — progress checkpoint

Baseline: 753 tests (76 Stage 4). Isolated PostgreSQL: scratchpad pgserver (see memory), port 54329.

## Design (decided)
- New app `apps/sleep` (namespaces `sleep`, `sleep_api` → MEDICAL_NAMESPACES; caregiver may write).
- Reuse: User.birth_date (DOB), User.timezone, HealthProfile.sex (not used for sleep math), height/weight =
  latest Measurement (no duplicate fields). New `SleepPlan` (1:1 profile): activity level, work schedule,
  wake time, planning target, usual duration, fall-asleep minutes, reminder switches. `SleepRecord` diary.
- Recommendations: AASM 2016 pediatric (4 m–18 y, incl. naps), AASM/SRS 2015 adults (≥7 h, min only),
  NSF 2015 newborn 0–3 m and adult planning ranges, CDC table (61–64: 7–9, 65+: 7–8). No bedtime calculator < 6 y.
- Day attribution: record belongs to the local date of waking (profile tz). Overlaps rejected.
- Notifications: Category SLEEP, producer in scheduler.produce, dedupe per type+local date (weekly: ISO week).

## Done
- Backup `backups/db-before-stage17-1.sqlite3` (integrity ok). Migrations applied to working DB: sleep 0001,
  core 0017, notifications 0004 (choices only).
- apps/sleep: models, recommendations, services (diary, analytics, guidance, summary), forms, views, templates,
  API (/api/v1/sleep/), template tags. Sidebar item after My Health (moon-stars icon). Language button no-wrap fix.
- Overview card; Health Analytics Sleep tab (after Blood pressure), overview stat card, CSV `sleep`, report/PDF
  section `sleep`; notifications category `sleep` + producer in scheduler.produce.
- Profile page shows calculated age.
- i18n ru/tg 100 % (3566). Docs: sleep-recovery.md, api.md, mobile-api.md, security-audit, production-readiness, README.
- Fixes found during the stage: DST duration (UTC subtraction); nap-only days = incomplete; "last night" pre-fill
  after midnight; pre-existing calendar-dependent DEMO-doctor tests (slot on weekend) made deterministic.
- Tests: 41 new (apps/sleep/tests.py). SQLite 794 OK; PostgreSQL 794 OK (6 SQLite-only skipped); Stage 4 76 OK.
- Browser: journey steps verified at desktop/tablet/375 px, en/tg; temp user + child profile removed.

## Status
Complete — pending acceptance. Flutter / final audit not started.
