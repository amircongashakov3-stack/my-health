# MY HEALTH — REST API (v1)

Base URL: `/api/v1/`. All responses are JSON. Errors use Django REST
Framework's format: `{"field": ["message", ...]}` for validation errors
(HTTP 400) and `{"detail": "..."}` for others.

## Authentication

Currently the API uses **Django session authentication** (the same session
as the website). Requests that change data (`POST`, `PATCH`) from a signed-in
session must send the CSRF token in the `X-CSRFToken` header — in the web app
use `MyHealth.api(url, options)` from `static/js/main.js`, which does this.

Token authentication for the Flutter apps will be added in Stage 9.

Unauthenticated requests to protected endpoints receive **403**.

## Language (Stage 14)

Supported codes: `en` (default), `ru`, `tg`. The response language is chosen by: the
signed-in account's `language` → the `myhealth_language` cookie → the `Accept-Language`
header → `en`. Responses carry `Content-Language`.

Only human-readable **messages** are translated (`detail`, validation messages, labels).
Field names, enum values (`status`, `kind`, `role`, …), error field keys, ids and ISO 8601
date-times are identical in every language — clients must branch on those, never on message
text. Medical data (medicine names, test names, values, units, ranges, notes) is returned
exactly as stored.

* `PATCH /api/v1/accounts/me/` with `{"language": "tg"}` saves the account language. Only
  `en`, `ru`, `tg` are accepted — any other code returns **400** `{"language": [...]}`.
  `PUT` stays **405**.
* `POST /api/v1/accounts/register/` stores the language active for the request (cookie or
  `Accept-Language`).
* AI Assistant messages accept an optional `"response_language": "en"|"ru"|"tg"`; other values
  return **400** `{"response_language": [...]}`. Without it the account language is used.
* Number inputs use a dot as the decimal separator (`"70.5"`). Lab values that could be read
  two ways (`1,234`) are refused until the report's number format is chosen.
* CSV exports keep English column headers in every language.

## Endpoints

### `GET /api/v1/status/` — public
Service health check. No personal data.

```json
{"service": "MY HEALTH", "version": "0.1.0", "api_version": "v1", "database": "ok"}
```

### `POST /api/v1/accounts/register/` — public
Creates an account. Does not sign in; the client signs in afterwards.

Request:
```json
{"email": "user@example.test", "first_name": "Anna", "last_name": "Tester",
 "password": "…", "password_confirm": "…"}
```
Responses: **201** with the profile (same shape as `/me/`); **400** on
duplicate email (case-insensitive), weak password, or mismatch.

### `GET /api/v1/accounts/me/` — signed in
The signed-in user's own profile. There is no user id in the URL, so a
client cannot request another account.

```json
{
  "id": 1, "email": "user@example.test",
  "first_name": "Anna", "last_name": "Tester", "birth_date": "1990-05-01",
  "country": "TJ", "country_name": "Tajikistan",
  "city": 2, "city_name": "Khujand",
  "language": "ru", "timezone": "Asia/Dushanbe",
  "avatar": "http://…/media/avatars/<random>.png",
  "profile_completion": 100,
  "date_joined": "…", "last_login": "…"
}
```
Never returned: password hash, `username`, `is_staff`, `is_superuser`,
permissions.

### `PATCH /api/v1/accounts/me/` — signed in
Partial update. JSON, or `multipart/form-data` to upload `avatar`.

Editable: `first_name`, `last_name`, `birth_date`, `country` (ISO code),
`city` (id), `language`, `timezone`, `avatar` (JPG/PNG/WebP ≤ 2 MB, or `null`
to remove). `id`, `email`, `date_joined`, `last_login` are read-only and
silently ignored. Validation: city must belong to the country; birth date
not in the future; time zone must be a valid IANA name. Changing `country`
without a `city` clears a city from another country.

`PUT` is not supported (**405**).

### `POST /api/v1/accounts/logout/` — signed in
Ends the session. **200** `{"detail": "Signed out."}`.

### `GET /api/v1/accounts/countries/` — public
`[{"id": 1, "code": "TJ", "name": "Tajikistan"}, …]`

### `GET /api/v1/accounts/cities/?country=TJ` — public
`[{"id": 2, "name": "Khujand", "country": "TJ", "timezone": "Asia/Dushanbe"}, …]`

## Audit log

Registration, sign-in, failed sign-in, sign-out, profile changes, password
change, password reset (request/complete), health profile changes and
measurement create/edit/delete (type and id only) are recorded in
`core.AuditLog` with time, IP and user agent. Only the action type and the
*names* of changed fields are stored — never passwords, tokens, reset links,
or field values.

## Personal Health (Stage 3)

All endpoints require sign-in and only ever touch the signed-in user's own
records. Another user's record id returns **404** (it is indistinguishable
from a record that does not exist).

### `GET / PATCH /api/v1/health/profile/`
```json
{"sex": "unspecified", "blood_type": "A+", "blood_type_confirmed": true,
 "allergies": "", "chronic_conditions": "", "notes": "", "updated_at": "…"}
```
`blood_type_confirmed` requires a `blood_type`. `PUT` → 405.

### Measurements — `/api/v1/health/measurements/`

| Method | URL | |
|---|---|---|
| GET | `/measurements/` | Paginated list, newest first |
| POST | `/measurements/` | Create |
| GET | `/measurements/{id}/` | One record |
| PATCH / PUT | `/measurements/{id}/` | Update (type cannot change) |
| DELETE | `/measurements/{id}/` | Delete (204); a "deleted" history entry is kept |
| GET | `/measurements/{id}/history/` | Change history of one record |

List filters: `kind`, `period` (`7`, `30`, `90`, `all`), `from` / `to`
(`YYYY-MM-DD`, user's time zone).

Kinds and units (units are set by the server):

| kind | unit | value | value2 | accepted input |
|---|---|---|---|---|
| `weight` | kg | weight | — | 1–500 |
| `blood_pressure` | mmHg | systolic | diastolic (required, lower than systolic) | 40–300 / 20–200, whole numbers |
| `pulse` | bpm | pulse | — | 20–250, whole number |
| `temperature` | °C | temperature | — | 30–45 |
| `sleep` | h | duration | — | 0.1–24 |
| `activity` | min | duration (+ optional `activity_type`) | — | 1–1440, whole number |
| `height` | cm | height | — | 30–260 |

The accepted ranges only catch typing mistakes. They are **not** clinical
reference ranges; the API never labels values as normal or abnormal.
`measured_at` (ISO 8601) is required and may not be in the future.

Example:
```json
POST /api/v1/health/measurements/
{"kind": "blood_pressure", "value": 122, "value2": 81,
 "measured_at": "2026-11-28T08:10:00+05:00", "comment": "morning"}
→ 201 {"id": 12, "kind": "blood_pressure", "kind_label": "Blood pressure",
       "value": 122.0, "value2": 81.0, "unit": "mmHg", "display_value": "122/81", …}
```

### `GET /api/v1/health/history/?measurement={id}`
All change records (`created`, `updated`, `deleted`) with a snapshot of the
values at that moment and the names of changed fields — also for deleted
measurements (`"exists": false`).

### `GET /api/v1/health/stats/?period=30`
Everything the My Health page shows: `latest` value per kind, descriptive
`stats` per kind for the period (count, min, avg, max, change between the first
and last record; for blood pressure also `min2`/`avg2`/`max2`/`change2`), and
chart `series` for weight, blood pressure, pulse and sleep (oldest first).

## Prescriptions (Stage 4)

All endpoints require sign-in and act only on the user's own prescriptions
(another user's id → **404**). Any edit returns a confirmed prescription to
`draft` until it is confirmed again.

| Method | URL | |
|---|---|---|
| GET | `/api/v1/prescriptions/scanner/` | What this server can do: local OCR, AI, limits |
| POST | `/api/v1/prescriptions/scan/` | Upload (`multipart`): `document`, `method` = `local` \| `ai` \| `none`, `ai_consent` |
| GET | `/api/v1/prescriptions/?status=draft` | List (`draft` / `confirmed`) |
| POST | `/api/v1/prescriptions/` | Create manually (JSON, with optional `items`) |
| GET / PATCH / DELETE | `/api/v1/prescriptions/{id}/` | Read, edit (header and/or `items`), delete (also deletes the document) |
| POST | `/api/v1/prescriptions/{id}/confirm/` | Confirm; **400** with `problems` until every item has a name and `verified: true` |
| GET | `/api/v1/prescriptions/{id}/document/` | The original file (`?download=1` to download) |
| DELETE | `/api/v1/prescriptions/{id}/document/` | Delete only the document and the text read from it (204); medicines are kept |

`PATCH` with `items`: items with an `id` are updated, items without one are
created, items not listed are removed. An `id` from another prescription → 400.

Scan rules: `method=local` with a photo returns **400** if the server has no OCR engine
(PDFs with a text layer are always accepted). `GET scanner/` reports this as
`local_ocr.images`. `method=ai` returns **400** unless AI is configured on the server
*and* `ai_consent=true`. Files: JPG/PNG/WebP/PDF, ≤ 10 MB, PDF ≤ 10 pages;
the type is checked from the file content.

Item fields: `medicine_name`, `strength`, `form` (`tablet`, `capsule`, `syrup`,
`suspension`, `solution`, `injection`, `drops`, `ointment`, `cream`, `gel`,
`spray`, `inhaler`, `powder`, `suppository`, `patch`, `other` or empty),
`instructions`, `quantity`, `duration`, `verified`; read-only recognition
trace: `was_recognised`, `source_text`, `recognition_confidence`,
`recognition_issues`.

## Medicines & reminders (Stage 5)

All endpoints require sign-in and only touch the user's own data (other ids → 404).

| Method | URL | |
|---|---|---|
| GET / POST | `/api/v1/medications/` | List (`?status=active|paused|completed`) / create. Create may include `stock_quantity`. From a prescription: `source_item` (an item of your **confirmed** prescription that you ticked as checked) **and** `confirm_details: true` |
| GET / PATCH / DELETE | `/api/v1/medications/{id}/` | `PATCH status` pauses/resumes/completes. `stock_quantity` is read-only here |
| GET / POST | `/api/v1/schedules/?medication={id}` | `time_of_day` ("08:00", user's local time), `dose_amount`, `weekdays` ([0=Mon … 6=Sun]), `note`. Prescription medicines need `confirm_schedule: true`. Duplicate time → 400 |
| GET / PATCH / DELETE | `/api/v1/schedules/{id}/` | Untouched future doses follow changes; recorded doses never change |
| GET | `/api/v1/reminders/today/` | Today's doses with `state` (`upcoming`, `due`, `not_recorded`, `taken`, `skipped`), `counts`, `next_dose` |
| GET | `/api/v1/reminders/history/` | `?medication=`, `?status=taken|skipped|not_recorded`, `?from=`/`?to=` (YYYY-MM-DD) |
| POST | `/api/v1/reminders/{id}/taken/` | Idempotent; subtracts stock once. `stock_warning` if stock was lower than the dose |
| POST | `/api/v1/reminders/{id}/skipped/` | No stock change |
| POST | `/api/v1/reminders/{id}/snooze/` | `{"minutes": 10|15|30|60}`, max 6 times, only when due |
| POST | `/api/v1/reminders/{id}/undo/` | Back to not recorded; stock deducted for it is given back |
| GET / POST | `/api/v1/inventory/` | List stock / `{"medication", "action": "refill"|"set"|"stop_tracking", "quantity"}` (never negative) |
| GET | `/api/v1/inventory/{medication_id}/` | Stock change log |
| GET | `/api/v1/notifications/` (`?unread=1`), `poll/` | In-app notifications; `poll/` returns ones the browser has not shown yet (`delivery: "in_app_only"`) |
| POST | `/api/v1/notifications/{id}/read/`, `/{id}/shown/` | Mark read / mark shown by a browser tab |

Conflicting actions (e.g. *skipped* on a dose recorded as *taken*) return **409**
with an explanation; nothing is changed. A skipped dose response carries a
neutral note: MY HEALTH does not give dosing advice.

## Pharmacy Finder (Stage 6)

All endpoints require sign-in. Pharmacy and price data is limited to the
**city in the user's profile** (and its country). Extra parameters such as
`?city=` are ignored. A user without a city gets **400**
`{"city": "Choose your city in your profile to use Pharmacy Finder."}`.
Pharmacies of other cities return **404**.

Every pharmacy, product and offer carries `is_demo`. DEMO records are
fictional and must be shown as DEMO by clients.

| Method | URL | |
|---|---|---|
| GET | `/api/v1/pharmacies/` | Active pharmacies in your city (`?demo=0` real only, `?demo=1` DEMO only) |
| GET | `/api/v1/pharmacies/{id}/` | One pharmacy (+ `is_favorite`); records a "recently viewed" entry |
| GET | `/api/v1/pharmacies/search/?q=` | Offers for a medicine name or active ingredient. `max_price` (local currency, ≥ 0), `in_stock=1`, `sort` = `price` \| `-price` \| `name` \| `updated`. Records a recent search |
| GET | `/api/v1/pharmacies/{id}/inventory/` | All offers of the pharmacy with price history; `provides_prices` tells whether the source has prices at all |
| GET | `/api/v1/medicines/catalog/` | Catalogue (`?q=`, `?ingredient=`), read-only |
| GET | `/api/v1/medicines/catalog/{id}/` | One product |
| GET | `/api/v1/medicine-prices/?medicine={catalog id}` | Offers for one product in your city, cheapest first, with history |
| GET | `/api/v1/medicine-comparison/?ingredient=` or `?medicine=` | Products with that active ingredient grouped by strength and form, lowest price **per currency** in your city. `interchangeable` is always `null` and `note` says a doctor or pharmacist must confirm any switch |
| GET / POST | `/api/v1/favorites/` | Your favourites / `{"pharmacy_id": …}` (a pharmacy of your city; 201 new, 200 existing) |
| DELETE | `/api/v1/favorites/{id}/` | Remove one of your favourites (others → 404) |

Offer fields: `price` (number or `null`), `currency` (ISO 4217),
`price_display`, `availability` (`in_stock`, `limited`, `out_of_stock`,
`unknown`), `quantity` (only when the source really reports it, otherwise
`null`), `is_demo`, `is_stale` (older than 7 days), `source`,
`data_updated_at`, `pharmacy` {id, name, address, latitude, longitude}.

Currency rule: prices are never converted. Search results are ordered with
your local currency first and other currencies after it as separate blocks;
`currencies` lists the currencies present and `currency_note` explains this.
Coordinates may be `null` (the source did not provide them).

## Lab reports (Stage 7)

All endpoints require sign-in; every object is limited to its owner (others
get **404**). Session clients need the CSRF token for writes. `PUT` is not
allowed — use `PATCH`. Lists are paginated (`count`, `next`, `previous`,
`results`).

| Method | URL | Purpose |
|---|---|---|
| GET | `/api/v1/lab-reports/?status=draft\|confirmed` | Your reports |
| POST | `/api/v1/lab-reports/` | Manual report (`lab_name`, `collected_on`, `title`, `notes`, `results[]`) — always a draft |
| GET/PATCH/DELETE | `/api/v1/lab-reports/{id}/` | Read / edit / delete (deletes the document file) |
| GET | `/api/v1/lab-reports/scanner/` | Available methods, local OCR & AI status, limits |
| POST | `/api/v1/lab-reports/scan/` | Multipart: `document`, `method` (`local`, `ai`, `none`), `ai_consent` |
| POST | `/api/v1/lab-reports/{id}/confirm/` | Confirm; **400** `{"problems": [...]}` if a row is incomplete or not checked |
| GET/DELETE | `/api/v1/lab-reports/{id}/document/` | Original file (`?download=1`), or delete only the file |
| GET/POST | `/api/v1/lab-reports/{id}/explanation/` | Latest descriptions / request matching (`{"ai_consent": true}`; confirmed reports only) |
| POST | `/api/v1/lab-reports/{id}/explanation/match/` | `{"result_id": id, "accept": true\|false}` — confirm or reject an AI suggestion |
| GET | `/api/v1/lab-results/pending-grouping/` | Confirmed results not yet in any test history, with `options` (tests with the same unit) |
| POST | `/api/v1/lab-results/{id}/group/` | `{"new": true}` (its own test) or `{"analyte": id}` (same unit only) |
| POST | `/api/v1/lab-results/{id}/ungroup/` | Take a result out of a test history |
| GET | `/api/v1/lab-reports/{id}/versions/` | History: `number`, `kind` (`confirmed`, `edited`), `snapshot`, `changes` (`item`, `field`, `old`, `new`) |
| GET | `/api/v1/lab-reports/compare/?a={id}&b={id}` | Two of your confirmed reports |
| GET | `/api/v1/lab-results/?analyte=&from=&to=` | Confirmed, checked results only (dates `YYYY-MM-DD`) |
| GET | `/api/v1/analytes/` | Tests with at least one confirmed result (`results` = count) |
| GET | `/api/v1/analytes/{id}/series/` | Trend points: `date`, `value` (null if not a plain number), `value_text`, `qualifier`, `unit`, `range_text`, `range_low`, `range_high`, `flag`, `lab` |
| POST | `/api/v1/analytes/{id}/merge/` | `{"target": id, "confirm": true}` — combine two names of the same test. Without `"confirm": true` → **400** with both tests for review; different units → **400** |
| GET | `/api/v1/analytes/{id}/merges/` | Names combined into this test |
| POST | `/api/v1/analytes/{id}/merges/{merge_id}/undo/` | Separate a combined name again |

**Result fields.** Editable: `id` (to keep an existing row), `name`,
`value_text`, `unit`, `range_text` (the lab's printed range, or empty),
`verified`. Read-only, derived on every save from the text fields:
`value_number`, `value_qualifier`, `range_low`, `range_high`, `flag`
(`above`, `below`, `within`, `unknown`, `not_numeric`), plus recognition
trace (`source_text`, `recognition_confidence`, `recognition_issues`,
`was_recognised`).

`PATCH` with `results` replaces the list: rows with an `id` are updated, rows
without are added, rows missing from the list are deleted. An `id` of another
report is rejected (**400**). **Any change returns a confirmed report to
`draft`**, and its results leave `lab-results`, `analytes` and `compare` until
`/confirm/` is called again. `status` cannot be set directly.

**Flags.** Computed only from the laboratory's printed range. With no range
the flag is `unknown` — there are no built-in normal values.

**Numbers.** Report field `number_format`: `""` (not chosen), `"dot"` or
`"comma"`; `format_hint` is a read-only hint from the document. Without a
format, a value or range number that can be read two ways (`1.234`, `1,234`,
`1,234.5`, `1 234`) gets `value_number: null` / no range bounds, flag
`unknown` and `number_warnings`; `/confirm/` returns **400**. Results carry
read-only `name_original`, `value_original`, `unit_original`,
`range_original` (as read) and `ai_unverified_fields`; when the latter is not
empty, `ai_fields_checked: true` is required to confirm. `PATCH` without real
changes does not change the status.

**Grouping.** Confirming a report does not add its results to any test
history; `analytes` and `series` contain only results the user grouped (or
that reuse a grouping the user confirmed for the same name and unit).

**Explanation response** (`explanation` in GET, the body of POST).
`state` is `current`, `stale` (the results changed since; `items` is empty)
or `failed`; `status` is `shown`, `partial`, `rejected` or `failed`. Each item
is built by the server from the reviewed catalog only: `result_id`, `name`,
`value_text`, `unit`, `flag`, `catalog_id`, `catalog_name`,
`what_it_measures`, `position_text`, `doctor_text`, `match` (`name` = exact
catalog name match, `user` = AI suggestion the user confirmed). An AI
suggestion awaiting confirmation has `pending: true`, `catalog_name` and
**no description**. `not_shown_count`
is the number of results without a description; `note` is the fixed
disclaimer to show with it. No AI-written text is ever returned.

## Medicine Alternatives (Stage 8)

Sign-in required (session + CSRF for writes). Reference data (products,
ingredients, sources) is the same for every user; personal data is limited to
its owner (others → **404**). Lists are paginated. Every product carries
`is_demo` and `source` (`code`, `kind`, `jurisdiction`, `license`,
`attribution`, `is_demo`).

| Method | URL | Purpose |
|---|---|---|
| GET | `/api/v1/medicine-products/?q=&strength=&form=&route=&release=&country=&rx_status=&manufacturer=&include_inactive=` | Search (`q`: brand, INN, synonym; `a + b` for several ingredients). Invalid filter → **400** |
| GET | `/api/v1/medicine-products/{id}/` | Details: ingredients (substance, active moiety, strength text, numerator/denominator, basis), form, routes, release, registration, `prescription_status` {`state`, `value`, `country`, `note`}, `characteristics` with `verification`, `evidence`, `notices` |
| GET | `/api/v1/medicine-products/{id}/matches/` | Groups (`key`, `label`, `products` with `differences`); `ordering`; `notices` (always). Inactive product → **400** |
| GET | `/api/v1/medicine-products/compare/?ids=1,2,3` | 2–4 distinct products (first = reference); `rows` of cells with `status`; `summary`; `notices`. DEMO with real → **400** |
| GET | `/api/v1/medicine-products/{id}/offers/` | Offers in the profile city only (no city → **400**); price, currency, availability, `is_stale`, `is_demo`, source, date |
| GET | `/api/v1/active-ingredients/?q=` · `/{id}/` · `/{id}/products/` | Substances (salts point to their active moiety); products containing the moiety |
| GET | `/api/v1/medicine-sources/` | Product data sources, jurisdiction, licence, last import |
| GET/POST | `/api/v1/my-product-links/` | Own links. POST `{"product", "medication" | "prescription_item", "confirm": true}` — without `confirm` → **400**; not own / draft prescription → **404** |
| POST | `/api/v1/my-product-links/{id}/reconfirm/` · DELETE `/{id}/` | Confirm again after a change / remove |
| GET/POST | `/api/v1/saved-comparisons/` | Own saved comparisons; POST `{"ids": [..2–4..], "title"}` |
| GET/DELETE | `/api/v1/saved-comparisons/{id}/` | With the current comparison table and `changed_products` |

Dimension `status`: `same`, `different`, `unknown`, `not_comparable`,
`conflicting`. Verification: `verified`, `demo`, `unverified`, `conflicting`,
`missing`. Group keys: `matching`, `matching_demo`, `different_strength`,
`different_salt`, `different_form`, `different_route`, `different_release`,
`different_registration`, `insufficient`. `notices` items: `key`, `en`, `ru`.

## Family Health (Stage 9)

Sign-in required (session + CSRF for writes); `PUT` is not allowed. Objects
you have no access to return **404** without detail.

**Acting in a family member's medical profile.** Send the header
`X-Profile-Id: <member id>` with any medical API request (health,
prescriptions, medications, schedules, inventory, reminders, notifications,
lab reports, analytes, lab results, medicine links, saved comparisons). Without
the header the request concerns your own profile. Without an active access the
response is **404** `{"detail": "No access to this profile."}`; a write your
role does not allow is **403**; deleting needs the owner role.

| Method | URL | Purpose |
|---|---|---|
| GET | `/api/v1/family/members/` | Profiles you can open, with your `role` |
| POST | `/api/v1/family/members/` | Create a dependent profile: `full_name`, `date_of_birth`, `relationship`, `authority_basis`, `authority_confirmed: true`, optional `sex`, `blood_type`, `allergies`, `chronic_conditions`, `height_cm`, `weight_kg`, `timezone` |
| GET/PATCH | `/api/v1/family/members/{id}/` | Details / update (owner, editor; for a linked adult only `relationship`, by the inviter) |
| POST | `/api/v1/family/members/{id}/archive/` · `/restore/` | Owner only |
| GET | `/api/v1/family/members/{id}/overview/` | Upcoming doses, intake (with `recorded_by`), blood pressure, confirmed prescriptions and lab reports — facts only |
| GET | `/api/v1/family/members/{id}/access/` | Access rows of a profile |
| GET/POST | `/api/v1/family/invitations/` | Sent and received; POST `{"kind": "share_profile", "member", "email", "role"}` or `{"kind": "request_access", "email", "role", "relationship"}` → returns `token` **once** |
| POST | `/api/v1/family/invitations/accept/` | `{"token", "consent": true}` |
| POST | `/api/v1/family/invitations/reject/` | `{"token"}` |
| POST | `/api/v1/family/invitations/{id}/cancel/` | Inviter |
| GET | `/api/v1/family/access/` | `held` (profiles you can open) and `on_my_data` (who can open yours) |
| PATCH | `/api/v1/family/access/{id}/` | `{"role": "viewer" \| "caregiver" \| "editor"}` — owner of a dependent profile, or the adult for their own data; `owner` can never be granted |
| POST | `/api/v1/family/access/{id}/revoke/` | Revoke (owner / the adult) or leave (grantee); immediate |

Dose objects now include `recorded_by`: `null`, `{"self": true}` or
`{"self": false, "name": "…"}`.


## Doctors & Clinics (Stage 10)

Sign-in required (session + CSRF for writes); `PUT` is not allowed. Objects you
have no access to return **404**. Lists are paginated:
`{"count", "page", "pages", "results"}`, 20 per page, `?page=`.
Unknown values (price, rating, experience, availability) are `null` — never
estimated. Every doctor/clinic has `source: {code, kind, is_demo, label}` and
`verified`.

### Directory — no patient data is ever returned

| Method | URL | Purpose |
|---|---|---|
| GET | `/api/v1/specialties/` | Active specialties (`code`, `name`) |
| GET | `/api/v1/doctors/` | `?city=<id>` (default: profile city) `&q=` (doctor or clinic name) `&specialty=<code>` `&language=<code>` `&max_price=` (city currency only) `&verified=1` `&sort=name\|price\|price_desc\|rating` |
| GET | `/api/v1/doctors/{id}/` | Details incl. qualifications, description, time zone, slot length |
| GET | `/api/v1/doctors/{id}/availability/?date=YYYY-MM-DD` | Free slots of that local day (`starts_at`, `ends_at`, `clinic`), `has_schedule`, `is_demo` |
| GET | `/api/v1/doctors/{id}/reviews/` · `/api/v1/clinics/{id}/reviews/` | Published reviews: `rating`, `comment`, `created_at` (anonymous) |
| GET | `/api/v1/clinics/` | `?city=&q=&kind=hospital\|private_clinic\|public_clinic\|diagnostic\|laboratory\|dental\|other` |
| GET | `/api/v1/clinics/{id}/` | Details incl. coordinates (or `null`), hours as published, doctor ids |
| POST | `/api/v1/reviews/{id}/report/` | `{"reason"}` — hides the review until moderation |

### Patient — medical namespace (`X-Profile-Id` for a family member)

| Method | URL | Purpose |
|---|---|---|
| GET | `/api/v1/appointments/?status=` | Appointment history of the profile |
| POST | `/api/v1/appointments/` | `{"doctor": id, "starts_at": "ISO with offset", "clinic"?: id, "kind"?: "consultation\|follow_up\|checkup\|test", "reason"?}` → **201** with `status: "requested"`, `confirmed: false`, `is_simulated` (DEMO doctor). The time must be a listed slot. |
| GET | `/api/v1/appointments/{id}/` | Details with `history` (`from`, `to`, `by` role, `at`, `note`) |
| POST | `/api/v1/appointments/{id}/cancel/` | `{"note"?}` |
| POST | `/api/v1/appointments/{id}/review/` | `{"rating": 1-5, "comment"?}` — completed appointments only, once |
| POST | `/api/v1/appointments/{id}/conversation/` | Start (or reopen the open) conversation with the doctor |
| GET | `/api/v1/conversations/` | `unread`, `last_message_at`, `status`, emergency `note` |
| GET | `/api/v1/conversations/{id}/` | Messages (marks them read) |
| POST | `/api/v1/conversations/{id}/messages/` | `{"body"}` ≤ 2000 characters; 20 per 10 min |
| POST | `/api/v1/conversations/{id}/close/` | Close |

### Provider — staff-approved accounts only (others: 404)

| Method | URL | Purpose |
|---|---|---|
| GET | `/api/v1/provider/appointments/?status=` | Own doctor's appointments with `patient_name` only |
| GET | `/api/v1/provider/appointments/{id}/` | Details |
| POST | `/api/v1/provider/appointments/{id}/confirm/` · `/reject/` · `/complete/` · `/cancel/` | `{"note"?}`; a conflicting confirmation → **409** |
| GET | `/api/v1/provider/conversations/` · `/{id}/` | Own conversations |
| POST | `/api/v1/provider/conversations/{id}/messages/` · `/close/` | Reply / close |
| GET | `/api/v1/provider/profile/` | Own public profile |
| PATCH | `/api/v1/provider/profile/update/` | Only `description`, `qualifications`, `experience_years`, `languages`, `consultation_price`, `currency`, `accepts_appointments`, `accepts_messages`, `appointment_minutes`, `timezone`; any other field → **400** |
| GET/POST/DELETE | `/api/v1/provider/profile/schedule/` | POST `{"type": "hours"\|"break", "weekday": 0-6, "start_time", "end_time"}` or `{"type": "off", "start_date", "end_date", "note"?}`; DELETE `{"type", "id"}` |
| POST | `/api/v1/provider/profile/apply/` | Any account: `{"full_name", "licence_reference", "specialty"?, "message"?}` — staff approve in the admin; verification is a separate staff step |

## AI Health Assistant (Stage 11)

Sign-in required (session + CSRF for writes); `PUT` is not allowed.
Medical namespace: send `X-Profile-Id: <member id>` to act in a family
member's profile (role rules apply; viewers cannot write). Conversations are
visible **only to the account that wrote them** and only in their profile;
anything else is **404**. No internal prompt, provider body or secret is ever
returned.

| Method | URL | Purpose |
|---|---|---|
| GET | `/api/v1/assistant/status/` | `available`, `provider`, `requires_consent`, `message`, `disclaimer` |
| GET | `/api/v1/assistant/limits/` | Requests in the last hour/day, `per_hour`, `per_day`, `remaining`, `messages_per_minute`, `max_message_chars`, `max_context_chars` |
| GET | `/api/v1/assistant/context/` | What can be selected in the open profile: confirmed `lab_reports` / `prescriptions` (`id`, `label`) and counts of `medications`, `intake`, `blood_pressure`, `appointments` |
| POST | `/api/v1/assistant/context/preview/` | `{"context": {...}}` → `records` (`code`, `source_type`, `label`) that would be sent, `truncated`. Sends nothing |
| GET | `/api/v1/assistant/conversations/?archived=1` | List |
| POST | `/api/v1/assistant/conversations/` | `{"title"?}` → 201 |
| GET | `/api/v1/assistant/conversations/{id}/` | Details with the latest 50 messages |
| PATCH | `/api/v1/assistant/conversations/{id}/` | `{"title"?, "archived"?: bool}`; other fields → 400 |
| DELETE | `/api/v1/assistant/conversations/{id}/` | Permanent → 204 |
| POST | `/api/v1/assistant/conversations/{id}/archive/` · `/restore/` | |
| GET | `/api/v1/assistant/conversations/{id}/messages/?page=` | History, 50 per page |
| POST | `/api/v1/assistant/conversations/{id}/messages/` | `{"content": "…" (≤ 2000), "consent": bool, "use_ai"?: bool, "context"?: {"lab_reports": [ids ≤ 3], "lab_history": bool, "prescriptions": [ids ≤ 3], "medications": bool, "intake": bool, "blood_pressure": bool, "appointments": bool}}` → **201** `{"messages": [...]}` |

Errors of the message endpoint: AI available but `consent` not `true` →
**400** `{"detail", "consent_required": true}` (nothing stored or sent);
a selected record that is not a confirmed record of the open profile or
unknown context keys → **400**; too many messages per minute → **429**.
AI usage limits, provider failures and invalid AI output do not fail the
request: a `role: "app"` message explains it.

Message objects: `id`, `role` (`user` / `app` = computed by MY HEALTH, not AI
/ `assistant` = AI), `status` (`complete`, `failed`, `unavailable`),
`content`, `created_at`, `consent_at`, `included_records`, `truncated`,
`urgent` (fixed emergency guidance), `cards` (deterministic facts),
`notices`, and for AI answers `summary`, `safety_guidance`, `limitations`,
`doctor_questions`, `sources` (validated record codes), `links` (internal
pages), `specialties` (real directory counts, DEMO counted separately),
`warnings`, `ai_generated`.

## Notification center (Stage 12)

Sign-in required (session + CSRF for writes); `PUT` is not allowed; a
notification that is not yours — or about a family profile you can no longer
open — is **404**. Account-level: no `X-Profile-Id` needed (each item says
which profile it concerns). The Stage 5 medication endpoints under
`/api/v1/notifications/` are unchanged.

| Method | URL | Purpose |
|---|---|---|
| GET | `/api/v1/notification-center/?category=&status=unread\|read\|all&page=` | List (20 per page) with `unread` |
| GET | `/api/v1/notification-center/{id}/` | One notification |
| GET | `/api/v1/notification-center/unread-count/` | `{"unread": n}` (`?refresh=1` also refreshes your medication reminders) |
| POST | `/api/v1/notification-center/{id}/read/` · `/unread/` | Mark |
| POST | `/api/v1/notification-center/{id}/dismiss/` | Remove from the list → 204 |
| POST | `/api/v1/notification-center/read-all/` | `{"category"?}` → `{"marked": n}` |
| GET/PATCH | `/api/v1/notification-center/preferences/` | `{"categories": [{"category", "in_app"?, "email"?, "push"?}], "settings": {quiet_hours_enabled, quiet_start, quiet_end, timezone, show_details_in_external, dose_lead_minutes (0–240), unrecorded_dose_reminders, course_end_reminders, appointment_lead_hours (0–168), family_notifications}}`; security cannot be turned off in the app |
| GET | `/api/v1/notification-center/channels/` | `in_app` true, `email` per server setting, `push` false |

Notification object: `id`, `category`, `category_label`, `kind`, `priority`
(`low`/`normal`/`high` — display only, never an emergency), `title`, `body`,
`is_demo`, `profile` (`{id, name, own}` or null), `url` (opens it through the
center, re-checking access), `target` (internal page), `read`, `created_at`,
`read_at`. Clients must render `title`/`body` as plain text.

## Health Analytics (Stage 13)

Sign-in required; read-only (`GET`; `POST`/`PUT` → 405). Medical namespace:
`X-Profile-Id` selects a family member's profile (any role with access).
Common query: `period=7d|30d|90d|6m|12m|custom` with `start`/`end`
(`YYYY-MM-DD`, custom only; ≤ 3 years; end not in the future) → invalid
values give **400**. Numbers are computed by MY HEALTH (no AI); `null` means
"no data", never 0.

| URL | Returns |
|---|---|
| `/api/v1/analytics/overview/` | Summary of all sections |
| `/api/v1/analytics/blood-pressure/` | `count`, `systolic`/`diastolic`/`pulse` `{avg, min, max, change_vs_previous}`, `previous`, `readings`, `pulse_readings` |
| `/api/v1/analytics/medications/?by=day\|week\|month` | `totals` {scheduled, taken, skipped, unrecorded, open, completed, taken_share_pct, recorded_adherence_pct}, `per_medication`, `buckets`, `schedules` |
| `/api/v1/analytics/labs/?analyte=<id>` | Confirmed `reports`, `analytes` (name, unit, counts by position), optional `analyte` series; other people's analyte → 404 |
| `/api/v1/analytics/prescriptions/` | `confirmed_count`, `awaiting_review`, `history`, `schedules` |
| `/api/v1/analytics/appointments/` | `counts` (DEMO in `simulated`), `specialties_visited`, `history` (`demo` flag) |
| `/api/v1/analytics/report/preview/?sections=a,b` | Report data. Sections: `blood_pressure, medications, intake, labs, prescriptions, appointments, profile` (default: all except `profile`) |
| `/api/v1/analytics/report/pdf/?sections=…` | `application/pdf` attachment |
| `/api/v1/analytics/export/blood-pressure\|intake\|labs/` | `text/csv` attachment |

Downloads are `private, no-store`; more than `ANALYTICS_EXPORTS_PER_HOUR`
exports per hour → **429**.


## Administration API (Stage 15)

Base `/api/v1/management/`. Session auth + CSRF; **GET/POST only** (PUT/PATCH/DELETE → 405); every
endpoint requires its capability (403 otherwise, recorded as `admin_denied`); no response contains
medical records, passwords, hashes, sessions or secrets. Errors: 400 validation (`{"field": [...]}`),
403 permission, 404 unknown object, 409 business rule (`{"detail": "..."}`).

| Method & path | Capability | Body |
|---|---|---|
| GET `overview/` | view_dashboard | — |
| GET `users/?q=&status=active\|suspended&country=` · GET `users/{id}/` | view_users | — |
| POST `users/{id}/suspend/` · `reactivate/` | manage_users | `reason`, `password` |
| POST `users/{id}/revoke-sessions/` | manage_users | `reason` |
| POST `users/{id}/roles/` | manage_roles | `roles` (list), `reason`, `password` |
| GET `roles/` | view_users | — |
| GET `provider-applications/?status=` · POST `provider-applications/{id}/decide/` | manage_providers | `decision` (under_review, approve, reject, suspend, reinstate, expire), `reason` |
| GET `doctors/` · `clinics/` · POST `doctors/{id}/visibility/` · `doctors/{id}/verification/` (same for clinics) | manage_providers | `visible` / `verify`, `method`, `reference`, `reason` |
| GET `pharmacies/` · POST `pharmacies/{id}/visibility/` | manage_directory | `visible`, `reason` |
| GET `geography/countries/` · `geography/cities/` · POST `geography/{kind}/{id}/active/` | manage_geography | `active`, `reason` |
| GET `tickets/` · GET `tickets/{ref}/` · POST `tickets/{ref}/reply/` · `tickets/{ref}/update/` | handle_tickets | `body`, `internal` / `status`, `priority`, `assigned_to` |
| GET `reviews/` · POST `reviews/{id}/decide/` | moderate_content | `decision` (publish, reject), `reason` |
| GET `notifications/` · POST `notifications/retry/` | view_notifications_ops / retry_notifications | `reason` |
| GET `announcements/` · POST `announcements/{id}/publish/` | manage_announcements | `password` |
| GET `ai/` | view_ai_ops | — |
| GET `audit/?action=` | view_audit | — |
| GET `system/` · GET `feature-flags/` · POST `feature-flags/{key}/` | view_config / manage_feature_flags | `enabled`, `reason`, `password` |

User side `/api/v1/support/`: GET/POST `tickets/` (`category`, `subject`, `message`), GET/POST
`tickets/{ref}/` (`body`). Only the requester's own tickets (404 otherwise); internal staff notes are never
returned. A disabled feature flag answers **503** `{"code": "feature_disabled", "feature": "<key>"}` on
both the module's web pages and its API.

## Sleep & Recovery (Stage 17.1)

Medical namespace `sleep_api`. Session authentication and CSRF apply. Send `X-Profile-Id` for an authorized family profile. There is **no PUT**: use PATCH. Another profile's record returns 404.

| Method | Path | Notes |
|---|---|---|
| GET | `/api/v1/sleep/recommendation/` | Age, category, `min_hours`/`max_hours` (`max_hours` is `null` when the source gives only a minimum), planning range, sources, `target_minutes`, `target_is_medical_requirement: false`, next schedule (`bedtime`, `sleep_onset`, `onset_range`, `daytime_sleep`), `needs` flags, last recorded day, guidance, disclaimer |
| GET | `/api/v1/sleep/summary/` | Recommendation plus `last_30_days` statistics |
| GET | `/api/v1/sleep/analytics/?period=7d\|30d\|90d\|6m\|12m\|custom&start=&end=` | Statistics plus per-day `recorded_minutes` (`null` = not recorded) and status; 400 for an invalid period |
| GET, PATCH | `/api/v1/sleep/preferences/` | `wake_time`, `target_minutes` (must be inside the planning range), `usual_minutes`, `fall_asleep_minutes`, `activity_level`, `work_schedule`, `remind_*`, `prepare_lead_minutes`; time-based reminders require `wake_time` |
| GET, POST | `/api/v1/sleep/records/?from=&to=` | Paginated (25). POST `sleep_start`, `woke_at` (ISO 8601 with offset), `sleep_type` (`main`, `nap`, `other`), `awake_minutes`, `quality` (1–5 or null), `awakenings`, `notes`. Response includes `duration_minutes` and `local_date` (day of waking). Overlap or invalid values return 400 |
| GET, PATCH, DELETE | `/api/v1/sleep/records/{id}/` | Viewers: read only. DELETE: owner and editor only |

Exports use the existing endpoints. Use CSV dataset `sleep`, or `sections=sleep` for the PDF/report. Both require the export permission.
