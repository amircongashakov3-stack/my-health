# Sleep & Recovery (Stage 17.1)

General, age-based sleep guidance plus a private sleep diary for every medical profile (own account and
authorized Family Health profiles). Deterministic Python only: no AI provider, no external service, and no
clinical validation is claimed.

## Architecture

| Part | Where |
|---|---|
| Models `SleepPlan`, `SleepRecord` | `backend/apps/sleep/models.py` (migration `sleep 0001`) |
| Age, recommendations, schedule | `apps/sleep/recommendations.py` |
| Diary validation, statistics, guidance, summary | `apps/sleep/services.py` |
| Pages `/app/sleep/…` (namespace `sleep`) | `apps/sleep/views.py`, `urls.py`, templates `sleep/*.html` |
| REST `/api/v1/sleep/…` (namespace `sleep_api`) | `apps/sleep/api_views.py`, `serializers.py`, `api_urls.py` |
| Analytics tab `/app/analytics/sleep/`, CSV `sleep`, PDF section `sleep` | `apps/analytics/{views,services,csv_export,report,pdf}.py` |
| Overview card | `core:dashboard` → `sleep/_overview_card.html` |
| Reminders | `apps/notifications/producers.py: sleep()`, called by `scheduler.produce` |
| Charts | `static/js/sleep-charts.js` (vanilla SVG, no CDN) |

Both namespaces are in `MEDICAL_NAMESPACES`. Write access: owner, editor and caregiver. Viewers can read
only. Deleting is limited to owner and editor, the same rule as other modules.

## Profile data: reused, not duplicated

| Spec field | Source |
|---|---|
| Date of birth / age | `User.birth_date` (family profiles: copied from the member). Age is **calculated**, never stored. |
| Biological sex | `HealthProfile.sex` (optional). **Not used** in any sleep calculation. |
| Height, weight | Latest `Measurement` of kind height/weight (My Health). Shown only. |
| Time zone | `User.timezone` |
| Activity level, work schedule, preferred wake-up time, usual duration, planning target, time to fall asleep | `SleepPlan` (all optional, nullable) |

No data was invented during migration. Existing users simply have no `SleepPlan` until they save settings.

## Age calculation

Age is calculated from `birth_date` on the profile's **local** date, so time zones are handled correctly. The
result has completed years, completed months and days.

- A 29 February birthday counts as completed on 1 March in common years. This matches the existing Family
  Health rule.
- A month counts as completed when the same day number is reached. For example, a baby born on 31 January is
  one month old on 1 March.
- Labels: under 1 month the age is shown in weeks or days, from 1 month to 2 years in months, and from 2 years
  in years.
- Future and pre-1900 birth dates are rejected by the existing profile validators.

## Recommendations (verified 2026-12-01; `GUIDELINE_VERSION`)

| Category | Age | Medical recommendation | Planning range | Source |
|---|---|---|---|---|
| Newborn | 0–3 months | 14–17 h / 24 h incl. naps | 14–17 | NSF 2015 (AASM gives none under 4 months) |
| Infant | 4–11 months | 12–16 h incl. naps | same | AASM 2016 pediatric consensus, CDC |
| Toddler | 1–2 years | 11–14 h incl. naps | same | AASM 2016, CDC |
| Preschool | 3–5 years | 10–13 h incl. naps | same | AASM 2016, CDC |
| School age | 6–12 years | 9–12 h | same | AASM 2016, CDC |
| Teen | 13–17 years | 8–10 h | same | AASM 2016, CDC |
| Young adult | 18–25 years | **≥ 7 h (minimum only)** | 7–9 (NSF, labelled) | AASM/SRS 2015, CDC; NSF 2015 |
| Adult | 26–60 years | **≥ 7 h (minimum only)** | 7–9 (NSF, labelled) | AASM/SRS 2015, CDC; NSF 2015 |
| Adult | 61–64 years | 7–9 h | same | CDC (from NSF) |
| Older adult | 65+ years | 7–8 h | same | CDC (from NSF) |

Citations:
- Paruthi S. et al., *J Clin Sleep Med* 2016;12(6):785–786. This is the AASM pediatric consensus, endorsed
  by the AAP.
- Watson N.F. et al., *Sleep* 2015;38(6):843–844. This is the AASM/SRS adult consensus.
- Hirshkowitz M. et al., *Sleep Health* 2015;1(1):40–43. This is the NSF recommendation.
- CDC, "About Sleep — How Much Sleep Do I Need?".

How the guidelines are combined, and their limits:
- **Adults 18–60.** The medical recommendation is a minimum only, so no maximum is invented and "above the
  range" is never shown for this group. The NSF 7–9 h range is used only so the user can choose a personal
  planning target, and it is labelled as such.
- **Age boundaries.** AASM counts teens as 13–18 and CDC counts adults from 18. Here an 18-year-old is an
  adult; this choice is documented, not hidden.
- **Children under 6.** Recommendations are total sleep per 24 hours, including naps, so **no bedtime
  calculator** is applied to them.
- **What never changes the numbers.** Height, weight, sex, activity level and work schedule are used only to
  choose general tips.
- **Planning target.** This is the user's choice within the planning range. The middle of the range is the
  default (8 h for adults). It is shown everywhere as "not a medical requirement".

## Schedule calculator

All arithmetic is done in UTC, then converted back to the profile's time zone, so daylight-saving changes are
handled correctly. A wall time inside a DST gap moves to the next real instant.

- The calculator uses the next occurrence of the preferred wake-up time.
- `onset = wake − target`.
- `bedtime = onset − time to fall asleep` (0–120 min, default 15).
- The onset range is `wake − planning max … wake − planning min`. For example, wake at 07:00 with an 8 h
  target gives onset 23:00, a range of 22:00–00:00, and bedtime 22:45.
- Night-shift or daytime sleep: the calculation is the same. If onset falls between 06:00 and 18:00, the label
  changes to "start of main sleep".
- Without a date of birth, a profile-completion link is shown. Without a wake-up time, only the
  recommendation is shown, with a "configure" action. Nothing is invented.

## Sleep diary

`SleepRecord` fields:
- `sleep_start` and `woke_at`, both timezone-aware.
- `awake_minutes`.
- `duration_minutes` = real elapsed minutes − awake minutes. Python subtracts same-tzinfo datetimes by wall
  clock, so both values are converted to UTC first. Without that, a night crossing a DST change gets the wrong
  duration; the test suite caught this.
- `local_date`: the **day of waking** in the profile's time zone. This is the attribution rule used by all
  analytics.
- Type: main, nap or other.
- `quality`: 1–5, optional.
- `awakenings`: optional.
- `notes`: private, ≤ 1000 characters.

Validation runs in the form, in the API and again in `services.save_record`:
- Waking must be after falling asleep.
- A period must be between 10 minutes and 24 hours.
- Waking cannot be in the future (5-minute tolerance).
- Awake time must be shorter than the whole period.
- **No overlap** with another record of the same profile. Touching intervals are allowed. Because overlaps are
  impossible, nothing is ever double-counted.

Database constraints:
- `woke_at > sleep_start`
- `quality` is null or between 1 and 5
- unique `(user, sleep_start)`

Indexes: `(user, local_date)` and `(user, sleep_start)`.

## Analytics (`services.analytics`)

- Daily totals are a single grouped query by `local_date`. The range is capped at 3 × 366 days, like Health
  Analytics.
- Each statistic is computed as follows:
  - **Average, minimum and maximum** cover recorded days only.
  - **Total** is the sum of recorded minutes.
  - **Missing days** are days in the period with no record. They are never counted as 0.
  - **Within, below and above** compare each recorded day with the recommendation for the **age on that
    day**. Days with no date of birth are reported as "not compared". A day with **only naps** (no main sleep) is "incomplete" and is never classified as short sleep. "Last recorded sleep" on the dashboard and Overview uses the latest day that has a main sleep.
  - **Quality** is the mean of the rated records.
  - **Naps** are reported as count, days with naps and average length.
  - **Bedtime and wake consistency** use a circular mean and circular standard deviation of main-sleep times,
    so midnight is handled correctly. They are shown only from 3 nights.
- Charts show daily, weekly and monthly averages, quality, and bedtime/wake times. Missing days are gaps. Bars
  below the range are amber **and** marked ▼.
- Labels say "recorded sleep", not total sleep. A day with only some of its sleep recorded is never presented
  as a definite deficit.
- No recovery score, no risk percentages, no diagnoses.

## Guidance

`services.guidance` picks general tips from the age group, activity level, work schedule and recorded patterns:
- fewer than 7 recorded days
- bedtime standard deviation above 60 minutes
- most recorded days below the range
- average nap longer than 60 minutes (adults only)
- many days rated poor

It always adds the "see a qualified professional" text for persistent excessive sleepiness, loud snoring,
breathing pauses or ongoing difficulty sleeping. It never mentions sleeping pills, treatment or a diagnosis.

## Notifications

- Optional switches:
  - prepare for bed (5–120 minutes before bedtime)
  - planned bedtime
  - wake-up time
  - record your sleep (wake-up + 15 minutes)
  - weekly summary (Sunday from 10:00)
- New notification category `sleep`, which can be switched off in Notification settings.
- Every scheduler pass creates a reminder only while it is still useful, within 60 minutes of its time.
- Deduplication key: `sleep:<kind>:<profile>:<wake date>` (weekly: `<ISO week>`). Repeated scheduler passes
  therefore never duplicate a reminder.
- A schedule change applies to reminders that have not been created yet.
- Recipients come from the existing `recipients_for` (owner plus managing family members with family
  notifications on). Suspended accounts and revoked access are excluded; `publish` re-checks access.
- Each recipient's quiet hours suppress the reminder.
- External previews are generic ("Sleep reminder"). E-mail stays mocked and push is a placeholder.
- The settings page states that this is **not an alarm clock**: nothing happens while the server or scheduler
  is off.

## Family, exports, privacy

- **Profile context.** The family middleware resolves the active profile and checks the role on every
  request, so revoking access takes effect immediately. Objects are always queried with
  `user=request.user`, so another profile's ID returns 404.
- **Exports.** The CSV dataset `sleep` (includes notes, formula-protected) and the PDF/HTML report section
  `sleep` (statistics, chart and periods, no notes) go through the existing export permission check
  (`can_export`), the rate limit and the audit log.
- **Audit log.** Only record IDs and the record type are logged; never times, durations or notes.
- **Admin access.** Sleep models are not registered in Django Admin, and administrative roles cannot reach the
  medical namespaces. Both are tested.

## Localization

- English, Russian and Tajik are at 100% (`locale_src/<lang>/sleep.json` plus JS strings in
  `javascript.json`).
- Notes are never translated.
- Terms for professional medical translation review: recommendation/planning target, sleep onset ("засыпание"
  / "хоб рафтан"), nap ("дневной сон" / "хоби рӯзона"), the age-category names, and the "see a professional"
  text.

## Testing

Run `python manage.py test apps.sleep`, with outbound network blocked. The suite has 41 tests covering:
- age, birthdays, leap years, infant months and time zones
- every age category, minimum-only adults, the spec example (07:00 → 23:00, range 22:00–00:00), night shifts
  and DST
- diary CRUD, DST duration, naps, validation, overlaps, duplicates and database constraints
- missing days, nap-only (incomplete) days, historical age categories, quality, circular consistency and the "last night" pre-fill after midnight
- pages in English, Russian and Tajik, the sidebar, empty states and settings
- the API (no PUT, IDOR, CSRF, invalid period), suspension and caching
- family separation, viewer write refusal, revocation, export permission, CSV formula protection, PDF, and that
  admin roles see no sleep data
- reminders: timing, idempotency, quiet hours, preferences, schedule changes, weekly summary, suspension and
  family revocation

## Known limitations

- **Diary input.** Sleep is self-reported. There is no device or wearable import.
- **Reminders.** They depend on the scheduler running.
- **Earlier sleep measurements.** The older My Health "Sleep" measurement (hours) remains as it was and is
  **not** merged into the diary. Mixing the two would double-count sleep.
- **Validation status.** Recommendations are general population guidance. They are not clinically validated
  for any individual, and there is no GDPR/HIPAA claim.
