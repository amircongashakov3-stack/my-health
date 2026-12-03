# Mobile API notes (for a future Flutter client — not implemented)

The future app uses the same REST API as the web front end (see `docs/api.md`):
- Session or token authentication must be added before a mobile client exists. Today only session
  authentication with CSRF is supported.
- Every medical request may carry `X-Profile-Id`, which selects an authorized family profile. Without it, the
  account's own profile is used.
- Administrators need MFA. Medical endpoints never require admin rights.

## Sleep & Recovery (Stage 17.1)

- Show the dashboard from `GET /api/v1/sleep/summary/`.
- Store `woke_at`/`sleep_start` with a UTC offset. The server calculates `duration_minutes` and `local_date`
  in the profile's time zone, so the client never computes durations.
- Charts: `GET /api/v1/sleep/analytics/?period=30d`. `recorded_minutes: null` means "not recorded" and must
  not be drawn as zero.
- Reminders are in-app notifications created by the server scheduler (`/api/v1/notifications/…`).
  Operating-system alarms would be a separate, local mobile feature. They must use `preferences.wake_time`
  and must not claim server delivery.
- Recommendation texts are general guidance. Always show `disclaimer`, and show `target_is_medical_requirement`
  as "planning target".
