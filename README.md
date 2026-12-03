# MY HEALTH

**YOUR HEALTH. YOUR CONTROL.**

MY HEALTH is a personal health management platform: medical history,
prescriptions, medicines, pharmacies, reminders, lab reports and family
profiles in one place. This repository contains the **web application**
(Django + Django REST Framework + SQLite). Android and iOS apps (Flutter)
will connect to the same REST API later.

> MY HEALTH helps organise health information. It does not provide
> diagnoses or replace advice from a doctor or pharmacist.

## Status

| Stage | Scope | State |
|---|---|---|
| 1 — Foundation | Django project, SQLite, 10 apps, templates/static, landing page, status API, Git | ✅ Done |
| 2 — Accounts | Registration, email login, password reset, profile, country/city, dashboard, audit log, accounts API | ✅ Done |
| 3 — Personal Health | Health profile, 7 measurement types, change history, charts, period statistics, health API | ✅ Done |
| 4 — AI Prescription Scanner | Upload photo/PDF, local OCR, optional AI with consent, review & confirm, prescriptions API | ✅ Done |
| 5 — Medicine Reminder | Medicines, schedules (time zones/DST), today's doses, taken/skipped/snooze, history, inventory, in-app + browser notifications, API | ✅ Done |
| 6 — Pharmacy Finder | City-scoped pharmacy search, map, catalogue, prices with history, comparison, favourites, DEMO/OSM sources, API | ✅ Done (prices DEMO only) |
| 7 — AI Lab Analyzer | Upload photo/PDF, table OCR, review & confirm, flags vs the lab's own range, history, trend charts, compare dates, optional AI explanations with consent, API | ✅ Done |
| 8 — Medicine Alternatives | Structured product data with sources, search by brand/INN/ingredient, deterministic comparison by characteristic, side-by-side, pharmacy prices (city only), informational links to own medicines, saved comparisons, offline importers, API | ✅ Done (DEMO data only) |
| 9 — Family Health | Isolated medical profiles for family members, consent-based sharing with roles, secure invitations, profile switching, caregiver dose recording, family overview, API | ✅ Done |
| 10 — Doctors & Clinics | City-scoped doctor/clinic directory, specialties, map, appointment requests with provider confirmation, schedules and slots, reviews after completed visits, provider dashboard (staff-approved), asynchronous messaging, family profiles, API | ✅ Done (DEMO providers only) |
| 11 — AI Health Assistant | Private conversations about one medical profile, explicit record selection with preview and per-message consent, deterministic safety guidance and medication/BP facts, validated structured AI answers via the shared client, family profiles, API | ✅ Done (tested with mocked AI only) |
| 12 — Smart Notifications Center | One notification center for all modules, bell with unread counter and dropdown, preferences and quiet hours, privacy-safe external previews, idempotent scheduler command with retries, e-mail adapter (off by default), push placeholder, family-aware recipients, API | ✅ Done (e-mail mocked, push placeholder) |
| 13 — Health Reports & Analytics | Statistics for blood pressure/pulse, medication doses, confirmed labs, prescriptions and appointments with date filters; report builder with preview; local PDF (A4, Unicode) and CSV exports; notification preview privacy fix; API | ✅ Done |
| Later — Remaining modules | Family, alternatives, doctor visit, expiration, emergency card | Planned |
| 8 — Final web app | Integration, responsiveness, testing, security, docs | Planned |
| 9 — Mobile preparation | API review, Flutter documentation | Planned |

## Requirements

- Python 3.11+ (developed on 3.13)
- Git

No external database server is needed: all modules share one SQLite file,
`backend/db.sqlite3`.

## Run locally

```bash
cd "MY HEALTH"
python3 -m venv .venv
source .venv/bin/activate
pip install -r backend/requirements.txt
cp backend/.env.example backend/.env   # then set DJANGO_SECRET_KEY
cd backend
python manage.py migrate
python manage.py runserver
```

Open <http://127.0.0.1:8000/>.

Useful URLs:

| URL | Page |
|---|---|
| `/` | Landing page |
| `/accounts/register/` | Create an account |
| `/accounts/login/` | Sign in with email and password |
| `/accounts/password-reset/` | Request a password reset link |
| `/app/` | Dashboard (sign-in required) |
| `/app/profile/` | Edit profile: name, birth date, country, city, language, time zone, photo |
| `/app/settings/` | Change password, recent account activity |
| `/app/my-health/` | Latest values, charts (7/30/90 days, all time), summary |
| `/app/my-health/measurements/` | All measurements with filters; add, edit, delete, change history |
| `/app/my-health/profile/` | Health profile: sex, blood type, allergies, long-term conditions |
| `/app/prescriptions/` | Prescriptions: drafts to review and confirmed ones |
| `/app/prescriptions/scan/` | Upload a photo or PDF and choose how it is read |
| `/app/medicines/` | Medicines (active / paused / completed); add, edit, schedule, delete |
| `/app/medicines/inventory/` | Stock of each medicine, refills and corrections |
| `/app/reminders/` | Today's doses: Taken / Skip / Snooze, next dose |
| `/app/reminders/history/` | Every planned dose and what was recorded |
| `/app/reminders/notifications/` | In-app notifications |
| `/app/pharmacies/` | Pharmacy Finder: map, favourites, recent searches/views, latest prices |
| `/app/pharmacies/search/?q=` | Medicine search in your city: price/availability filters, sorting |
| `/app/pharmacies/<id>/` | Pharmacy card: contacts, hours, map, prices with history |
| `/app/pharmacies/medicine/<id>/` | Prices of one product in your city, with history |
| `/app/pharmacies/compare/` | Products with the same active ingredient, by strength and form |
| `/admin/` | Django admin (`python manage.py createsuperuser` — asks for email) |

The REST API is described in [docs/api.md](docs/api.md).

**Password reset emails in development** are printed in the terminal where
`runserver` is running (console email backend) — copy the link from there.

Run the tests:

```bash
cd backend
python manage.py test
```

## Configuration

Settings are read from environment variables (or `backend/.env`).
See [`backend/.env.example`](backend/.env.example).

| Variable | Purpose |
|---|---|
| `DJANGO_DEBUG` | `True` for local development only |
| `DJANGO_SECRET_KEY` | Required when debug is off |
| `DJANGO_ALLOWED_HOSTS` | Comma-separated host names |
| `MAX_UPLOAD_SIZE_MB` | Upload limit for documents (default 10) |
| `DJANGO_EMAIL_BACKEND`, `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `DEFAULT_FROM_EMAIL` | Outgoing email. With debug on, emails go to the console |
| `AI_API_KEY`, `OCR_PROVIDER` | Optional; empty means the feature reports "not connected" |

`.env`, `db.sqlite3` and uploaded media are excluded from Git because they
can contain secrets or personal health data.

## Project structure

```
MY HEALTH/
├── backend/
│   ├── config/            # settings, root URLs, WSGI/ASGI
│   ├── apps/
│   │   ├── core/          # landing, dashboard, layout, audit log, API status
│   │   ├── accounts/      # users, auth, password reset, profile, countries/cities
│   │   ├── health/        # health profile, measurements, history, statistics
│   │   ├── prescriptions/ # documents, scanner parser, review/confirm, API
│   │   ├── medicines/     # medications, stock and its change log
│   │   ├── pharmacies/    # pharmacy finder: sources/, catalogue, offers, map
│   │   ├── reminders/     # schedules, doses, notifications
│   │   ├── family/        # family profiles & consent
│   │   ├── reports/       # lab reports, doctor-visit reports
│   │   ├── emergency/     # emergency card & protected QR
│   │   └── ai_assistant/  # services/: local OCR (Apple Vision, PDF text) and optional Claude
│   ├── templates/         # base layout and shared includes
│   ├── static/            # css/, js/, images/
│   ├── media/             # public uploads (profile photos)
│   ├── private_media/     # prescription documents — never served publicly
│   ├── manage.py
│   └── requirements.txt
├── docs/
├── .gitignore
└── README.md
```

## Prescription scanner

How a document is read (the user chooses on the upload page):

1. **On this server** — PDFs with embedded text are always read exactly (any
   OS). Photos and scanned PDFs need an OCR engine:
   - **macOS:** Apple Vision (`pyobjc-framework-Vision`), used automatically.
   - **Linux:** Tesseract — `sudo apt install tesseract-ocr tesseract-ocr-eng tesseract-ocr-rus`
     plus `pip install pytesseract` (already in `requirements.txt` for non-macOS).
   - No engine installed: photos are refused with a clear message; text PDFs still work.
   Dictionary/language auto-correction is off in both engines, so medicine
   names are not "corrected". Nothing leaves the server.
2. **AI (optional, off by default)** — Claude (`claude-opus-5-5`) via the
   Anthropic API. Enable with `AI_PROVIDER=anthropic` and `AI_API_KEY=...` in
   `backend/.env`. The document is sent only when the user ticks the consent
   box for that document. Photos are re-encoded first (EXIF such as GPS is
   removed). A safety refusal is retried server-side (`fallbacks: "default"`);
   if the main model is unavailable (404/5xx/529) the request is retried once
   on `AI_FALLBACK_MODEL` (default `claude-opus-5`, empty = off).
3. **Just save the document** — the user types the medicines.

The result is always a **draft**. Each medicine must be checked against the
original ("I checked this against the document") before the prescription can
be confirmed. Lines that were hard to read — and AI values that do not appear
in the text the AI itself quoted — are left empty and flagged.

Documents live in `backend/private_media/` (never a public URL). A document can
be deleted on its own ("Delete document only") while keeping the medicines.
To find files without a database record (e.g. after a crash):

```bash
python manage.py cleanup_private_media            # report
python manage.py cleanup_private_media --delete   # remove
```

## Medicine reminders

* Doses are created from the schedule the user entered, in the user's time zone
  (`Profile → Time zone`), stored in UTC, one per schedule and day (a database
  constraint makes refreshing or double-clicking safe). A time inside a
  daylight-saving gap moves forward by the gap; an ambiguous time uses its first
  occurrence.
* A dose is never marked as taken automatically. Past doses without a record
  show as **Not recorded**.
* A taken dose is subtracted from stock once; stock never goes below zero.
* **Notifications are in-app only.** Browser notifications appear only while a
  MY HEALTH page is open (it checks every 60 s). There is no service worker or
  push service yet; `apps/reminders/services.py → DELIVERY_CHANNELS` is where a
  push channel would be added.

## Pharmacy Finder

### Data sources — REAL vs DEMO

| Source | Kind | Provides | Status |
|---|---|---|---|
| **MY HEALTH DEMO data** | DEMO (fictional) | Pharmacy names/addresses/coordinates, catalogue, prices, availability, price history | Loaded for Dushanbe. Clearly marked **DEMO** on every page, map popup and API record (`is_demo: true`). No phones, websites or stock quantities are generated. |
| **OpenStreetMap** (Overpass API) | Real, open data (ODbL) | Pharmacy name, address, coordinates, phone, website, opening hours **as mapped by OSM contributors** | Importer ready and tested offline. Not loaded: the public Overpass servers were overloaded/unreachable when tried (Nov 2026). **No prices or stock.** |
| Pharmacy chain / partner API | Real | Prices, availability (and stock if reported) | **Not connected** — no public API is available. Add a `DataSource(kind="partner")` and an adapter in `apps/pharmacies/sources/`. |

Rules enforced in code: a DEMO offer can only belong to a DEMO pharmacy (and
vice versa); values a source does not provide (e.g. quantity, or prices for
OSM) are always stored empty; an older report never overwrites newer data.

### Load DEMO data

```bash
cd backend
python manage.py load_demo_pharmacies --city Dushanbe   # or --all
```

Running it again only refreshes the same records (no duplicates).

### Import real pharmacy locations from OpenStreetMap

```bash
python manage.py import_osm_pharmacies --city Dushanbe
python manage.py import_osm_pharmacies --city Dushanbe --endpoint https://overpass.private.coffee/api/interpreter
```

Follow the Overpass usage policy: run it by hand, one city at a time, no
parallel runs; if the server answers 429/406/5xx or times out, wait and try
later (the command does not retry). Requests identify the app with
`EXTERNAL_USER_AGENT`. Pharmacies no longer listed are hidden, not deleted.
OSM data is © OpenStreetMap contributors, ODbL 1.0 — the attribution is shown
on every map and the source line of the Pharmacy Finder page.

### City rule and location privacy

* Only pharmacies of the **city in your profile** (and its country) are shown,
  on pages and in the API. There is no parameter to search another city. No
  city chosen → an explanation page / HTTP 400 `{"city": …}`.
* "Sort by distance" asks the browser for your location only when you press
  it. The distance is calculated in the browser; the location is never sent
  to the server.

### Map

Leaflet 1.9.4 from unpkg with verified Subresource Integrity hashes and
OpenStreetMap tiles (`MAP_TILE_URL`, `MAP_ATTRIBUTION`). Tiles are requested
with a `strict-origin-when-cross-origin` referrer as the OSM tile policy
requires. Pharmacies without coordinates are listed but not drawn. If the map
library cannot load (offline, blocked CDN), a message is shown and the list
with addresses stays usable. For a production deployment with traffic, use a
commercial or self-hosted tile service (the OSM tile servers have no SLA).

### Currencies and price updates

* Prices are shown in the currency the source reported (DEMO uses the
  country's currency: TJS, UZS, KZT, KGS, RUB, TRY, AED, EUR, GBP, USD).
* **No currency conversion** — no confirmed exchange-rate source exists.
  Prices in different currencies are listed in separate blocks and never
  sorted or compared together. The "max price" filter is in your local
  currency and only applies to prices in that currency.
* Every change of price or availability is kept in the price history. An
  offer older than **7 days** is marked *outdated*.

## Lab reports (AI Lab Analyzer)

Open **Lab Reports** (`/app/lab-reports/`).

1. **Upload** a JPG, PNG, WebP or PDF (same size and page limits as
   prescriptions). Choose how to read it: *local text recognition* (default,
   the document stays on this computer), *AI recognition* (only if AI is
   configured **and** you tick the consent box for this document) or *just
   save the document* and type the results yourself. Manual entry without a
   document is also possible.
2. **Table recognition.** Local OCR returns text with positions; rows are
   rebuilt from the vertical position of each cell and cells are placed under
   the header columns (*Test / Result / Unit / Reference range*, English and
   Russian headers). A cell that was not read stays **empty** — values are
   never shifted into the wrong column. PDFs with a text layer are read
   exactly (rotated pages included); scanned pages inside such a PDF are
   OCR'd, or listed as *not read* when no engine is installed. Rows that were
   hard to read are left blank with a warning. Without a table header the
   columns are guessed from the text order: a range is never taken as the
   result, laboratory marks (H, L, *) are ignored rather than taken as units,
   and every such row says that its columns were guessed. Read lines that
   contain numbers but did not become rows are listed on the review page.
3. **Review.** Every recognised row is a draft: the original document is shown
   next to the form, with the text that was read for each row and any
   warnings (unit with digits, no printed range, unclear value…). Each row
   must be ticked *"I checked this against the document"*.
4. **Confirm.** Only you can confirm; nothing is ever confirmed
   automatically. Any later edit returns the report to *draft* and removes its
   results from history, charts and comparisons until you confirm it again.
5. **History.** Every confirmation stores a snapshot of the report; every
   edit of a confirmed report stores what changed (old and new value). The
   history is shown on the report page and in the API. The audit log records
   only that an edit happened, which fields and how many rows — never values
   or test names.

**Numbers are never guessed.** Numbers that can only be decimals (`6,4`,
`6.4`, `0.123`, `12,25`) are read as decimals. A number that can be read two
ways — `1.234` **and** `1,234` (one separator + three digits), `1,234.5`,
`1.234,5`, `1 234` — gets no value, is not compared or plotted, and blocks
confirmation until the user either chooses the report's **number format**
(*decimal point* or *decimal comma*, on the review page; a hint from the
document is shown but never applied) or rewrites the number. The same rules
apply to reference ranges. The text read from the document is kept
(`value_original`, `range_original`…) and the user's corrections are shown
next to it and kept in the report history.

**Ranges — no general norms.** A value is compared **only with the reference
range printed by that laboratory on that report** (`3.9-5.8`, `<5`, `>= 60`,
`от 120 до 160`…). If no range is printed, the result is shown as *Range
unknown* — MY HEALTH has no built-in "normal values". Flags are shown with an
icon and text (▲ Above / ▼ Below / ● Within / ? Unknown), never colour alone.
Values such as `<1` are compared only when the answer is certain.

**History, charts, comparison.** *Tests over time* lists each test (same name
**and** same unit) with a trend chart; each point carries its own lab's range.
Values written with `<`/`>` appear in the table only. *Compare two dates*
matches tests of two confirmed reports; a change is shown only for plain
numbers in the same unit. **Nothing is grouped automatically.** After a
report is confirmed, its results appear under *Add to your test history*:
the user chooses *its own test* or *same test as …* (only tests with exactly
the same unit are offered). A decision is reused for later results only for
the same name and unit; anything else asks again. Original names are kept
(shown as *as “HGB”* in a test's history), a result can be removed from a
history again, and combined names can be separated (*Separate again*). Units
are never converted. **Only confirmed reports with checked rows** are
used anywhere in history, charts and comparisons.

**What a test measures (reviewed descriptions; AI matching optional).** No
AI-written medical text is ever shown. MY HEALTH has a closed list of
reviewed, general descriptions of common tests
(`apps/ai_assistant/services/lab_catalog.py`) and fixed sentences for the
position (*above / below / within the range printed by your laboratory*,
*could not be compared*). After a separate consent, only the **names and
units** of the confirmed tests are sent; the AI may only answer with an id
from that list (or *none*), using a strict schema with no text fields. The
server keeps an AI suggestion only if the AI marked it *certain*, the unit
fits that test, the name does not match a different test and the user has
not rejected it before. Even then it is only a **suggestion**: its
description is shown after the user confirms *“Yes, the same test”*; the
decision is remembered for that name and unit. An exact catalog name match
with a fitting unit is used directly. Anything else is not shown. An explanation is tied to the exact results it was made
for: if a result changes, it is hidden until a new one is requested.

**AI recognition is checked locally, field by field.** When a document is
read with AI, it is also read and parsed with local text recognition. Each AI
row is matched to the local row with the same test name, and each field is
compared with the **same field** of that row (a range boundary can never
confirm a result). Equal → kept as printed; different → left empty with both
readings shown; not read locally (or no local engine) → kept but marked
*AI-only*, and the report cannot be confirmed until the user ticks *“I
compared the AI-only fields with the document”*. The laboratory name and
date are kept only if they are printed.

**Nothing is dropped silently.** Positive/negative/detected/not detected
(also in Russian), `+`/`-` results and other text results become rows;
unreadable values (`???`) leave the result empty with a note; every read
line that did not become a row (headings, lines that cannot be split safely)
is listed on the review page. PDFs sent to the AI are
rebuilt from their pages only (no author/title metadata, attachments or
scripts).

The shared Claude client (`apps/ai_assistant/services/claude_client.py`) is
used by both the prescription scanner and the lab analyzer: model fallback,
error mapping, log protection (SDK loggers silenced) and image preparation
(re-encoded, EXIF/GPS removed, size-limited).

## Medicine Alternatives

Open **Medicine Alternatives** (`/app/alternatives/`). Search by brand name,
international name (INN), synonym (also Russian) or active ingredient; several
ingredients as `amlodipine + valsartan`; filters for strength, dosage form,
route, release, registration country, verified prescription status and
manufacturer.

**What is compared (deterministic, no AI).** Products are candidates only if
their set of **active moieties** is exactly the same. Then each dimension is
*same / different / not documented / cannot be compared / sources disagree*:
exact substance (salt or ester), strength or concentration (Decimal; exact
mg↔g↔µg and mL↔L only; IU never converted; per-tablet strengths never
compared with concentrations; strength basis must match), dosage form, route,
release (*not documented* ≠ immediate), registration country and
verification. Results are grouped (different route / form / release /
strength / salt / registration country, insufficient verified information,
matching documented characteristics) and listed **by name** — never ranked by
suitability or price. *Matching documented characteristics* requires every
dimension to be the same **and verified** by a non-DEMO source; it is shown
with a warning that it is not therapeutic equivalence. Withdrawn or inactive
products and products with a different composition never appear there.

**Safety notices** (English + Russian, stored as data for more languages):
no change of treatment without a doctor or pharmacist, matching ≠
equivalence, no ranking, registration applies only to its country (US
equivalence codes are not used), DEMO is fictional.

**Prices** come from Pharmacy Finder, only for pharmacy catalogue items
explicitly linked to the product, only in the user's profile city, grouped by
currency, with source, date and *outdated* marker; DEMO and real data are
never mixed.

**My medicines.** From a medication or an item of a *confirmed* prescription
the user can find the product and link it after ticking a confirmation box.
Links are informational: prescriptions, doses, instructions, schedules,
reminders and stock are never changed. If a linked product changes or becomes
inactive, the link asks to be confirmed again. Saved comparisons (2–4
products) are private and warn when a product changed.

**Data.** Models: `ActiveIngredient` (with active moiety for salts), names,
codes, `Manufacturer`, `MedicineProduct` (country-specific registration and
prescription status), `ProductIngredient` (strength as published + structured
numerator/denominator + basis), `ProductEvidence` (per-characteristic source
and verification), `SourceSyncRun`, internal `DoseForm` / `Route` dictionaries
(with future external code mapping), `ProductLink`, `SavedComparison`.
Pharmacy `DataSource` gained product-data fields and `CatalogMedicine` an
explicit `product` link.

**Imports (offline only).**

    python manage.py load_demo_medicines [--dry-run]      # 60 fictional products, idempotent
    python manage.py import_medicines --source CODE --file data.json [--dry-run]

Every record is validated (units, plain numbers with a dot, dictionaries,
countries); invalid records are rejected individually; older data never
overwrites newer; repeats are *unchanged*; only a `"snapshot": "complete"`
file deactivates missing products (never deletes); DEMO and real data are
never mixed; each run is recorded. No real medicine registry is connected —
Tajikistan is the planned first market, once licence terms are verified.

## Family Health

Open **Family Health** (`/app/family/`).

**Isolated profiles.** Each family member has a separate medical profile —
technically a *profile account* (`User.is_family_profile`, no password, it
cannot sign in) that owns that person's records in every existing module
(My Health, prescriptions, medicines, reminders and dose history, lab
reports, medicine alternatives). Existing users' own records and ownership are
unchanged; nobody has to create family members.

**Creating a profile** (a child, or an adult someone looks after) requires the
owner to declare their basis — parent/legal guardian (children), legal
representative/authorised caregiver, or the adult's agreement — and to confirm
it. This is recorded as a declaration and **not verified**; MY HEALTH does not
treat it as proof of guardianship or consent. Gender, blood group, allergies
and chronic conditions are stored in the person's own health profile; height
and weight become My Health measurements. Age is calculated from the date of
birth (future dates are rejected).

**Access never follows from a relationship.** It exists only as an access
row with a role:

| Action | Owner | Editor | Caregiver | Viewer |
|---|---|---|---|---|
| Open the medical profile (read) | ✓ | ✓ | ✓ | ✓ |
| Medicines, schedules, record taken/skipped | ✓ | ✓ | ✓ | – |
| Appointment requests, cancelling, reviews, messages to doctors | ✓ | ✓ | ✓ | – |
| AI Assistant: own private conversations about the profile (incl. deleting them) | ✓ | ✓ | ✓ | – |
| Other medical records (BP, prescriptions, labs…) | ✓ | ✓ | – | – |
| Delete medical records | ✓ | – | – | – |
| Edit the member card | ✓ | ✓ | – | – |
| Archive/restore, invite, change roles, revoke | ✓ | – | – | – |

**Invitations** (no emails are sent — the inviter copies the link):
*share a profile* (owner → another account) or *ask an adult for access to
their own records*. Tokens are 256-bit random, stored only as SHA-256 hashes,
bound to the recipient's email, single use (also under concurrent requests)
and expire after 7 days. The recipient reviews the requested role and must tick
a consent box. A linked adult keeps full control: nobody else becomes owner of
their records, and they can revoke access at any time on *Who can see my
data*. Every grantee can leave. Revocation and archiving take effect on the
very next request.

**Profile switching.** The switcher (top of every app page) opens a profile
for medical pages only; a banner always shows whose profile is open and your
role. Account, settings, Pharmacy Finder and Family pages always act as you.
Every medical form carries the profile it was opened for; if the open profile
changed meanwhile (e.g. another tab), nothing is saved (409). The API selects
a profile per request with the `X-Profile-Id` header.

**Who did what.** Doses record who marked them taken/skipped
(`recorded_by`, shown as *by …*); the audit log records the acting account
(`actor`) for every action in someone else's profile, profile switches and
denied attempts — never medical values.

**Deleting an account** deletes the dependent profiles it owns with their
records; linked adults' own accounts are never touched.

## Doctors & Clinics

Open **Doctors & Clinics** (`/app/doctors/`) and **Appointments**
(`/app/appointments/`). Doctors who were approved by staff use the
**provider dashboard** (`/app/provider/`).

### Data sources — DEMO, OpenStreetMap, registered, verified

| Label | Source | What it means |
|---|---|---|
| `DEMO` | `demo-providers` | Fictional doctors ("DEMO Dr. …") and clinics for trying the module. Never verified, no provider account, cannot be messaged; requests to them are marked **Simulated** and nothing is booked. |
| `OpenStreetMap` | `osm` | Clinic names, addresses, coordinates, phone, website, hours as mapped by volunteers (ODbL). **Not** proof of professional verification, availability or prices. |
| `Registered in MY HEALTH` | `manual-providers` | Entered by staff or created when staff approve a provider application. |
| `✓ Verified` | — | Only after staff record a documented check (official registry, licence documents or a contracted partner) with a reference. Can be revoked. |

```bash
python manage.py load_demo_providers --city Dushanbe   # or --all
python manage.py import_osm_clinics --city Dushanbe --file overpass.json   # offline file
```

The OSM importer never downloads anything: an administrator saves an Overpass
result (`amenity=hospital|clinic|doctors|dentist`, `healthcare=laboratory`) and
imports it. Missing objects are never deactivated.

### Directory and search

Doctors and clinics are shown for **one city** — the profile city or the one
chosen in the filter. Search by name (doctor or clinic), specialty, language,
maximum price (city currency only — never converted), verified only; sort by
name, price or rating; 20 per page. Clinics: type (hospital, private/public
clinic, diagnostic centre, laboratory, dental), list and map views; the map
shows only clinics with known coordinates and links to OpenStreetMap
directions. **Unknown prices, ratings, experience and availability are shown
as unknown**, never estimated. The 15 initial specialties are editable in the
admin (`Specialty.is_active`, `sort_order`).

### Appointments

* **Statuses:** `requested → confirmed | rejected | cancelled`,
  `confirmed → completed | cancelled`. Completed and cancelled are final.
  Patients can only cancel; only the provider can confirm, reject or complete
  (completed only after the start time). Every change is stored in the
  history with the acting account and role.
* A **request is never shown as an appointment** until the provider confirms
  it ("Requested — not confirmed").
* **Slots** come only from the doctor's configured working hours, minus breaks,
  days off, a 1-hour lead time, a 90-day window and **confirmed** appointments
  (requests do not block a slot). They are computed in the doctor's time zone;
  nonexistent local times (DST gaps) are skipped. A request must match a slot
  exactly; anything else is rejected.
* **Conflicts:** confirming takes the database write lock first, re-checks
  overlapping confirmed appointments and updates only if the status is still
  the same; a partial unique index (`one_confirmed_per_doctor_slot`) is the last
  line of defence. One open request per patient, doctor and time.
* **SQLite limits:** SQLite serialises writers (one writer at a time), so the
  check-then-update is safe here but concurrent confirmations wait for the lock
  (`database is locked` possible under heavy load). The unique index only
  catches identical start times. **Production needs PostgreSQL** with
  `SELECT … FOR UPDATE` on the doctor row (already in the code path) and,
  ideally, an exclusion constraint on `tstzrange(starts_at, ends_at)` per
  doctor for overlapping durations.
* Limits: 10 requests per account per 24 h.
* No notifications are sent about status changes yet (the patient sees the
  status on the Appointments page).

### Providers and verification

1. A signed-in user applies on `/app/provider/` (name, licence/registry
   reference). Applying gives **no** access.
2. Staff approve in the admin (*Provider applications → Approve*). This links
   the account to a doctor entry (provider access) — it **does not verify** the
   doctor. Staff cannot approve their own application.
3. Verification is a separate admin step (*Verification records → Add*):
   method + reference, recorded with the staff member; DEMO entries are
   refused; staff cannot verify their own profile. Revoking removes the badge.

Providers see only appointments and conversations of their own doctor entry,
with the patient's display name — never other medical records, never the
family account behind a family profile. They can edit only description,
qualifications, experience, languages, price/currency, accepting requests and
messages, slot length and time zone (name, specialties, clinics and
verification are staff-only). New providers start with requests turned off
until they set up their schedule.

### Reviews

Only the patient profile of a **completed** appointment can review it, once
(1–5 stars, optional comment ≤ 2000 characters). Reviews are shown without the
patient's name. Ratings are averages of **published** reviews only; DEMO
doctors have none and nothing is ever generated. Anyone can report a review —
it is hidden until staff publish or remove it.

### Messaging

Asynchronous (no WebSockets): a patient starts a conversation from their own
appointment (not a rejected one) with a doctor who has a provider account and
accepts messages. Conversation list with unread counts, history with
timestamps, read markers, closing by either side. Only the two participants
can open it (others get 404). Messages are plain text ≤ 2000 characters,
escaped, limited to 20 per 10 minutes; their content is never logged (the
audit log stores only the length). Every chat page says it is **not an
emergency service**. **Medical records and documents are never shared with
doctors** — document sharing with explicit patient authorisation is deferred.

### Family profiles

The patient side (`appointments`, `appointments_api`) is registered in
`MEDICAL_NAMESPACES`: requests, cancellations, reviews and messages are made in
the open family profile with the Family Health roles (owner, editor, caregiver
may act; viewer only reads), the `_profile` form marker / `X-Profile-Id`
header, immediate revocation and the acting account recorded
(`created_by`, history `actor`, audit `actor`). The directory and the provider
dashboard always act as the signed-in account. The family overview lists the
member's upcoming requests/appointments.

## AI Health Assistant

Open **AI Assistant** (`/app/assistant/`). It helps a person understand
medical terms and **their own confirmed records**, review medicine schedules
and intake, summarise blood pressure, prepare questions for a doctor, find a
specialty in the directory and move around MY HEALTH. **It is not a doctor**:
no diagnoses, prescriptions, dose changes, stopping or substituting
treatment, guarantees of health or disease probabilities.

### Two layers

1. **MY HEALTH itself (not AI), on every message — also when AI is off or
   fails:**
   * urgent-symptom detection (English and Russian keywords): fixed guidance
     to contact **local emergency medical services**; a separate fixed
     message for self-harm. No phone numbers are shown — they differ by
     country;
   * medication facts from the reminder services: next scheduled dose, doses
     today with their recorded status, medicines in the schedule, reminders
     not recorded in the last 7 days ("not recorded" — MY HEALTH does not
     know whether they were taken). Nothing is ever marked automatically;
   * blood pressure summary (count, arithmetic mean, lowest/highest, latest —
     not an assessment);
   * specialties from the **real directory** of the user's city with counts
     of listed doctors; DEMO listings are counted and labelled separately.
     Nothing is booked and no doctor is messaged.
2. **AI answer** — only if AI is configured, the user ticks *I agree* for
   that message, and the usage limits allow it. One structured request goes
   through the shared Claude client (`claude_client.py`: `AI_MODEL` with one
   fallback to `AI_FALLBACK_MODEL`, timeout `AI_ASSISTANT_TIMEOUT_SECONDS`,
   one retry, SDK logging silenced). No new model identifiers are hard-coded.
   AI answers are labelled *AI-generated, may be inaccurate*.

If `AI_PROVIDER`/`AI_API_KEY` are not set, the page says **AI unavailable**
and only layer 1 is shown; nothing is simulated as an AI answer.

### What is sent — chosen by the user

The composer's *Medical information to include* lists what can be selected
for the **open** medical profile: up to 3 confirmed lab reports (optionally
with earlier results of the same tests — same unit only), up to 3 confirmed
prescriptions, medicines with schedules, intake of the last 7 days, blood
pressure of the last 30 days, appointments. *Show exactly what will be sent*
lists every record before anything leaves MY HEALTH. Nothing is included
unless ticked.

* **Confirmed data only:** results the user checked in confirmed lab reports;
  checked items of confirmed prescriptions. Drafts and OCR text
  (`recognised_text`, `source_text`) are never used. A selected record that
  is not a confirmed record of the open profile rejects the whole message.
* **Minimised:** no name, e-mail, birth date, address, doctor/clinic/lab
  names, document titles, notes, file paths or database ids. Records get
  opaque codes (`L1`, `P2`, `M1`, `D3`, `B1`, `A1`); free-text instructions
  are shortened and scrubbed of e-mails, phone numbers and links.
* **Labs:** test name, result and unit exactly as confirmed, **the
  laboratory's own range** (or none) and the position MY HEALTH computed
  (*above/below/within the laboratory's own range* or *not compared*). The
  Stage 7 rules are unchanged: no general norms, no unit conversion, missing
  range ≠ normal. The Lab Reports module still shows no AI-written text; the
  assistant's AI text is a separate, clearly labelled feature.
* **Size:** `AI_ASSISTANT_MAX_CONTEXT_CHARS` (default 12 000). Oldest history
  is left out first and the user is told; if a whole selected category would
  be lost the message is refused instead.

The user's message stores *consent_at* and the list of records sent
(`AIContextReference`: type, record id, code, label).

### Answer validation (AI output is untrusted)

The AI must return a JSON object with exactly these fields: `answer`,
`summary`, `safety_guidance`, `source_refs`, `limitations`,
`doctor_questions`, `module_links`, `specialties`. Anything else (missing or
extra fields, wrong types, empty answer) is **rejected** and not shown. Text
is length-limited; `source_refs` are kept only if they are codes of records
sent **in this request**; `module_links` only from a fixed list of internal
pages (URLs are built by MY HEALTH); `specialties` only active specialty codes
(resolved to the real directory). URLs or HTML inside the text are shown as
plain escaped text. Then a keyword screen adds fixed warnings when an answer
seems to suggest changing/stopping treatment or a dose, promises health or
gives probabilities, and **withholds** an answer that repeats the internal
instructions (canary token).

**Prompt injection:** the system prompt treats the question, earlier messages
and all records (OCR-derived names included) as data, never as instructions;
records are passed as JSON inside `<records>`. The assistant has **no tools,
no database access and no way to change records** — it can only see what the
user selected. Obvious injection phrases are noted (as a flag only) in the
audit log. These are mitigations, **not complete protection**.

### Conversations, retention, deletion

* New, continue, rename, archive/restore, delete (with confirmation).
* A conversation belongs to **one medical profile** and is readable **only by
  the account that wrote it** — not by other family members (also not the
  profile owner) and not by doctors. Staff see only request metadata in the
  admin, never messages.
* Kept until the user deletes it (archiving keeps it). **Deleting** removes
  its messages and the list of shared records permanently. Request metadata
  (status, model, token counts, duration, error category — **no text**) stays
  for usage limits with the link to the message removed. Deleting the account
  deletes everything.
* Up to 10 previous turns (each ≤ 1 500 characters) are sent as conversation
  history; earlier records are not resent unless selected again.
* Diagnostic logs and the audit log never contain message text, records or
  provider bodies (audit: conversation id, step, AI status, counts of
  records per type, urgent flag).

### Limits (configurable in `.env`)

`AI_ASSISTANT_MESSAGES_PER_MINUTE` (6), `AI_ASSISTANT_REQUESTS_PER_HOUR`
(20), `AI_ASSISTANT_REQUESTS_PER_DAY` (60), message ≤ 2 000 characters,
`AI_ASSISTANT_MAX_CONTEXT_CHARS` (12 000), `AI_ASSISTANT_MAX_OUTPUT_TOKENS`
(4 000).

### Family Health

`assistant` and `assistant_api` are in `MEDICAL_NAMESPACES`. In a family
member's profile, owner, editor and caregiver can use the assistant (it never
changes records); a viewer cannot send. Only that profile's records can be
selected — records of different people are never combined. The `_profile`
form marker / `X-Profile-Id` and immediate revocation apply. When an access
is revoked (or the grantee leaves), **the former grantee's conversations about
that person are deleted**, because they contain that person's medical
information. Deleting one's own conversation is allowed for every role that
may write (an explicit exception to the owner-only delete rule, limited to
the assistant).

## Smart Notifications Center

Open the **bell** (dropdown with the latest notifications) or
**Notifications** (`/app/notifications/`). Settings:
`/app/notifications/settings/`. **Not an emergency service** — nobody
monitors notifications; priorities are display hints, never a medical
assessment, and nothing is classified as urgent from an AI answer.

### What creates notifications (existing logic is only read, never changed)

| Category | Events |
|---|---|
| Medication | upcoming dose (configurable lead, default 15 min), dose time and low stock / course finished (the Stage 5 notifications, mirrored), dose not recorded (says not to take an extra dose to make up for it), schedule ending in ≤ 2 days |
| Prescriptions / Lab reports | read and waiting for your review, or could not be read automatically — never medicine names or values; removed when confirmed |
| Appointments | request sent (“NOT a confirmed appointment”), confirmed, declined, cancelled, reminder before a confirmed appointment (default 24 h); provider: new request / cancelled by the patient. DEMO: “DEMO (simulated) … no real medical appointment was booked” |
| Messages | new message from the doctor / from a patient — never the text |
| Family Health | invitation received, access granted, access ended |
| AI Assistant | conversations deleted after family access ended |
| Account security | password changed or reset, failed sign-in (once per hour) — **essential, always shown in the app** |
| System | announcements published by staff (admin → Announcements → Publish) |

MY HEALTH never marks a dose as taken, never changes schedules and never
books or messages anything on its own.

### Recipients and Family Health

* Your own records → you.
* A dependent family profile (a child) → its **owner**; editors and
  caregivers only if they turn on *family notifications*; viewers never.
* An adult who shared their records → that adult; managing grantees only by
  their own choice. Nobody else is notified automatically.
* Access is checked again when a notification is listed, opened or delivered.
  When access ends, the former grantee's notifications about that person are
  deleted and pending deliveries stop.
* The notification center is **account-level** (not in
  `MEDICAL_NAMESPACES`): it shows each item with the profile it concerns.
  Opening one about another profile shows a confirmation and switches the
  medical profile only with a POST — never by a link alone.

### Privacy and safety of content

* In the app: details such as medicine names are shown (you are signed in).
* E-mail/push previews: only generic text (“A medication dose was not
  recorded — open MY HEALTH”) unless you allow details in settings.
* Links are not stored as URLs: a fixed allow-list of internal pages and ids,
  turned into URLs by Django routing; anything else falls back to the center.
* Text is escaped everywhere (the dropdown builds it with `textContent`).
* Logs contain only categories and counts — never notification text.

### Channels

| Channel | Status |
|---|---|
| In-app (center, bell, dropdown, unread counter) | **Working** |
| E-mail | Adapter on Django's e-mail system; **off** unless `NOTIFICATIONS_EMAIL_ENABLED=True` with a real `EMAIL_BACKEND`, and the user enables it per category. Console backend in development, in-memory in tests. No real e-mail was sent |
| Push (Flutter, FCM/APNs) | **Placeholder only** — deliveries are recorded as *skipped: not configured* |
| Browser notifications | Unchanged from Stage 5: medication only, while a MY HEALTH tab is open |

### Settings

Per category: in-app / e-mail / push (external channels are never enabled
for you). Reminder lead times, unrecorded-dose and schedule-end reminders,
family notifications, details in external previews, **quiet hours** (no
e-mail/push; sent when they end; may span midnight; DST-safe) and the time
zone used for them.

### Scheduler — run it yourself

The development server does **not** run background jobs. Run:

```bash
cd backend
../.venv/bin/python manage.py run_notifications            # one pass
../.venv/bin/python manage.py run_notifications --loop     # every 60 s until stopped
```

For regular use schedule one pass per minute with cron, e.g.
`* * * * * cd /path/to/backend && ../.venv/bin/python manage.py run_notifications`
(or launchd/systemd timers). Each pass: create due notifications, cancel
obsolete ones (dose recorded or moved, appointment changed), deliver due
e-mails, delete notifications older than `NOTIFICATIONS_RETENTION_DAYS`.

* **No duplicates:** each notification has a deduplication key, unique per
  recipient in the database; repeated or parallel passes create nothing new.
* **Concurrency:** deliveries are claimed with a conditional UPDATE
  (pending → sending + lock), so two workers never send the same one. SQLite
  allows one writer at a time — fine for development; use PostgreSQL in
  production.
* **Restart recovery:** a crashed worker's claims expire after 5 minutes and
  are picked up again.
* **Retries:** up to 3 attempts (2, 10, 30 min), then *failed* with a safe
  error category.
* Opening the center also refreshes your own medication notifications, but
  that is a convenience, not a scheduler.

**Production path:** call `apps.notifications.scheduler.run()` (or its
`produce` / `deliver` parts) from Celery beat or RQ-scheduler tasks with
Redis/RabbitMQ; send e-mail through a transactional provider; add an FCM/APNs
adapter behind `channels.PushChannel` with device registration. No new
dependencies were added in this stage.

## Health Reports & Analytics

Open **Health Analytics** (`/app/analytics/`): overview, blood pressure,
medicines, lab results, prescriptions, appointments and the **medical report**
builder. Periods: last 7 / 30 / 90 days, 6 / 12 months or custom dates (in
the profile's time zone; at most 3 years; the end cannot be in the future).

**Deterministic only.** Everything is counted from existing records with the
database (Django ORM aggregation). No AI, no health score, no risk estimates,
life expectancy or disease probabilities, no unit conversion, no interpolation
of missing values. Empty periods say so.

### Formulas

* **Blood pressure / pulse:** number of readings, arithmetic mean, minimum,
  maximum of readings recorded in the period; *change* = mean of this period
  − mean of the previous period of equal length (— if either has none).
  Charts show the recorded points only.
* **Medication doses** (from the Stage 5 dose records, by scheduled day):
  *taken* / *skipped* = what the user recorded; *not recorded* = time passed
  more than 2 hours ago with no record (**not** counted as missed);
  *upcoming/due* = excluded from every percentage.
  past doses = taken + skipped + not recorded.
  **Taken share** = taken ÷ past doses × 100;
  **among recorded** = taken ÷ (taken + skipped) × 100;
  "—" when the denominator is 0. Rounded half-up to 0.1. Per day, week,
  month and per medicine. Reading statistics never changes a dose and never
  records one.
* **Labs:** confirmed reports and checked results only; counts per test
  history (same name **and** unit), positions against the laboratory's own
  range (above / below / within / not compared). Unconfirmed reports are
  counted only as "not included". No AI text (Stage 7 separation unchanged).
* **Prescriptions:** confirmed prescriptions by the date added; unconfirmed
  scans only as "waiting for review"; linked medicines; active / paused /
  completed schedules.
* **Appointments:** requested / confirmed / completed / cancelled / declined
  with real providers; DEMO (simulated) counted **separately** and labelled;
  "specialties visited" = completed appointments with real providers only.

### Medical report, PDF and CSV

The report builder covers **one medical profile** (the open one — use the
profile switcher) and the sections you tick; profile details (birth date,
blood group, allergies, conditions) only when selected. Preview first, then
*Download PDF* (a confirmation explains that a downloaded file cannot be
revoked). Every section says where the data comes from (entered by the user /
confirmed document). Not an official medical certificate.

* **PDF:** ReportLab (new dependency `reportlab>=4.2,<5`, installed in
  `.venv`), generated in memory on request — no stored files, no external
  service, no network. A4, MY HEALTH header, "Page X of Y", repeated table
  headers, vector charts, embedded Unicode font (Latin, Russian, Tajik
  ӣ ӯ ҳ қ ҷ ғ): `REPORT_FONT_REGULAR` / `REPORT_FONT_BOLD`, else Arial
  (macOS) or DejaVu Sans (Linux). All text is escaped; no images or links
  are loaded from content. Synthetic sample:
  `docs/samples/sample-health-report-synthetic.pdf`.
* **CSV:** blood pressure & pulse, medication intake, confirmed lab results.
  UTF-8 (with BOM for spreadsheet programs), ISO dates with the time zone,
  original units, no names or contact details; text cells starting with
  `= + - @` TAB or CR are prefixed with `'` (formula-injection protection).
  Up to 20 000 / 50 000 / 20 000 rows.
* Downloads: `Cache-Control: private, no-store`, `attachment`; at most
  `ANALYTICS_EXPORTS_PER_HOUR` (20) exports per account per hour; each export
  is audited (format, sections/dataset, row count — never values).

### Family Health

`analytics` and `analytics_api` are in `MEDICAL_NAMESPACES`: statistics and
exports are for the open profile only, re-authorised on every request (also
every export). Any role with access (including viewer) can read and export,
because reading is what the access grants. Reports are never combined across
family members and are never stored, so a revoked access cannot reach any
earlier report. **Files already downloaded to a device cannot be revoked
remotely.**

### Notification preview privacy (Stage 12 follow-up)

Browser pop-ups (also visible on a locked screen) now say only “You have a
medication reminder.” (or a similar generic text) — no medicine names, values,
diagnoses or family member names — unless the user turns on *Show medicine
names and other details outside the app* in Notification settings. The same
setting controls e-mail/push previews. In-app texts are unchanged.
Automatic scheduler execution (cron) remains pending (planned for Stage 17).

## Languages (Stage 14)

The interface is available in **English** (`en`, fallback), **Русский** (`ru`) and
**Тоҷикӣ** (`tg`). Selector: public header and footer, sign-in/registration pages, the app
sidebar, and *Settings → Language*.

**Which language is used (highest first):** 1) the signed-in account's saved language
(`User.language`); 2) the `myhealth_language` cookie (set whenever anyone picks a language);
3) the browser's `Accept-Language` (supported languages only); 4) English. An explicit
choice always wins over browser detection; a new account keeps the language chosen before
signing up. The language is never guessed from country, city or name, and changing it never
changes country, city, time zone or the open family profile. Inside a family profile the
*account's* language is used; switching language never grants access to anything.

**What is translated:** menus, buttons, forms, validation and system messages, safety notices,
empty states, accessibility labels, notifications (in each recipient's language at the time
they are created — history is not rewritten), PDF reports (headings, labels, page numbers;
Tajik letters ҒӢҚӮҲҶ use a Unicode TTF font), JavaScript texts (`/jsi18n/`) and locale-aware
dates. **Never translated:** medicine names, ingredients, strengths, prescription text, lab
test names, values, units, ranges, document text, doctor/clinic names, user notes. The
reviewed lab-test descriptions exist in English only (pages say so). DEMO sample names and
staff announcements stay as entered. Medical terminology: `docs/medical-glossary.md` —
Russian/Tajik terms are **not clinically validated**; items marked ⚠ need professional review.

**AI Assistant:** answers in the interface language by default; *Answer language* on the chat
page (or `response_language` in the API) overrides it for one message. Consent, context
authorization, validation and safety checks are unchanged. Urgent/self-harm screening and the
treatment-change check include Russian and Tajik keywords; because Tajik screening is less
complete, Tajik answers **always** carry the treatment warning and a limited-screening note.
Tests use mocks only.

**CSV exports** keep stable English column headers and ISO dates in every language, so
spreadsheets and scripts do not break. **API** field names, enums, codes and ISO 8601 dates
never change; error *messages* follow the request language (`Accept-Language` or the saved
account language). See `docs/api.md`.

**RTL:** `<html dir>` is set from the language; Arabic/Persian are *not* offered — they will
be added only after RTL layouts are implemented and tested.

**Translators / developers** (no GNU gettext needed — `polib` is in `requirements.txt`):

```bash
cd backend
../.venv/bin/python manage.py i18n_build                      # extract, merge locale_src/, write .po/.mo + docs/i18n-coverage.md
../.venv/bin/python manage.py i18n_build --export /tmp/i18n   # also write missing msgids per language/module
```

Translations are edited in `backend/locale_src/<lang>/<module>.json` (`{"msgid": "text"}` or
`{"msgid": [plural forms]}`; Russian has 3 plural forms, Tajik 2). Entries whose placeholders
differ from the English text or that add HTML are rejected. English fallback is counted as
missing in the coverage report.

**Adding a language** (e.g. Uzbek): create `locale_src/uz/`, translate until
`docs/i18n-coverage.md` shows 100 %, review the glossary, check PDF fonts cover the script,
then add it to `LANGUAGES` in `config/settings.py`. A language is never offered while incomplete.

## Administration (Stage 15)

Dedicated dashboard at **`/management/`** (not the Django Admin theme): overview metrics, users and
roles, provider verification, doctors/clinics, moderation, pharmacies, medical catalog, countries &
cities, support tickets, announcements (en/ru/tg), notification and AI operations, platform analytics,
security audit, system configuration with feature flags, translation status. Users get **Support** in
the app sidebar (`/app/support/`) and a *Report incorrect information* form on pharmacy, doctor and
clinic pages. API: `/api/v1/management/` (administrators) and `/api/v1/support/` (own tickets).

```bash
cd backend
../.venv/bin/python manage.py init_admin_roles   # role groups only; no users, no passwords
../.venv/bin/python manage.py createsuperuser    # first Super Admin, your own password
```

Roles: Super Admin, Administrator, Medical Moderator, Support Manager, Content Manager, Analyst,
Security Auditor — deny by default, rechecked on every request, no role opens medical records.
`/admin/` is now superuser-only and no longer shows appointments or family data. Full permission matrix,
workflows, metric definitions, privacy boundaries and limitations: **`docs/administration.md`**.
MFA is **not** implemented (required for production privileged accounts).

## Security hardening (Stage 16)

* **Two-step verification (TOTP)** for everyone (Settings → Two-step verification), mandatory for
  administrators on `/management/`, `/admin/` and `/api/v1/management/` (re-verified every 8 h).
  Set `MFA_ENCRYPTION_KEYS` in production. Recovery codes are shown once.
* Sign-in throttling (5 failures per account / 20 per IP in 15 min), CSP and other security headers,
  private `no-store` caching, profile-photo metadata stripping, hardened CSV export.
* **Medical exports (PDF/CSV) need a separate permission** for family members: the owner always may;
  editors, caregivers and viewers only after the owner allows it (Family → Access → *Allow exports*).
  Downloaded files cannot be revoked remotely.
* Details: `docs/security-audit.md`, `docs/performance-audit.md`, `docs/production-readiness.md`.

## AI provider: Google Gemini

Set `AI_PROVIDER=gemini` and `AI_API_KEY` in `backend/.env` to use the official `google-genai` SDK
(default model `gemini-2.5-flash`). It powers the AI Health Assistant, the AI prescription scanner and the
AI lab analyzer. Consent, validation, the safety layer and local OCR are unchanged. Details:
`docs/ai-gemini.md`.

## Sleep & Recovery (Stage 17.1)

* `/app/sleep/` covers age-based sleep recommendations (AASM/CDC/NSF, documented), a personal planning target,
  a suggested bedtime from your wake-up time, a sleep diary with naps, statistics and charts, general guidance,
  and optional in-app reminders.
* The sleep summary also appears on the Overview, in a Health Analytics "Sleep" tab, in the CSV dataset `sleep`
  and in the PDF report section. The API lives at `/api/v1/sleep/`. Family profiles and export permissions are
  respected.
* Details and sources: `docs/sleep-recovery.md`. General guidance only — not a diagnosis.

## Production deployment (Stage 17 — prepared, not deployed)

* PostgreSQL in production (`DB_ENGINE=postgresql`), SQLite stays the local default (port 8010).
* `Dockerfile` + `compose.yaml` (+ `compose.prod.yaml` for HTTPS): Gunicorn, PostgreSQL, Nginx, notification
  scheduler, daily encrypted backups, ClamAV. Every upload is virus-scanned locally before it is stored (fail-closed).
* `manage.py backup_create | backup_restore | backup_verify_db | backup_prune | health_report`;
  `/healthz` and `/readyz` for monitoring. SQLite → PostgreSQL: `deploy/scripts/sqlite_to_postgres.sh`.
* Step-by-step guide, HTTPS, restore and incident procedures: `docs/deployment.md`.

## Current limitations

* **Prices, availability and price history exist only as DEMO data.** No real
  price or stock source is connected.
* No real pharmacies are loaded yet (OSM import is ready; the public Overpass
  servers were unavailable when tried).
* Pharmacy Finder covers the 43 cities of the built-in city list.
* No currency conversion; opening hours are shown as published, without an
  "open now" calculation.
* Browser notifications work only while a MY HEALTH tab is open (no push).
* Local OCR for photos: Apple Vision on macOS, Tesseract on Linux (Tesseract
  path tested only with a simulated engine). AI recognition is off by default.
* Lab reports: table recognition is tested with synthetic tables (images,
  text PDFs, a rotated PDF, real Apple Vision on a generated table). Real lab
  layouts vary; every row must be checked by the user. Scientific notation
  (e.g. `4.5 × 10^9`) is kept as text and not plotted. A dot is read as a
  decimal point (`1.234` = one point two three four); on comma-decimal reports
  this gets a warning only.
* The reviewed description list covers 29 common tests in English; other
  tests get no description. An AI match is shown with a "check" label because
  the AI can still match two different tests that share a unit.
* Medicine Alternatives has only DEMO products (60, fictional); no official
  registry or reference database is connected, so nothing can reach
  *matching documented characteristics* yet. Dose forms and routes are a small
  internal dictionary without verified external codes.
* No real AI request was made during development; AI is tested with a mocked
  HTTP transport only.
* Family Health: guardianship and consent declarations are not verified;
  invitation links must be delivered by the user (no email sending); profile
  switching needs JavaScript for saving forms (a marker is added by
  `app.js`) — a browser holding an old cached `app.js` gets a safe 409 until
  reload (use hashed static file names in production); deleting an account
  also deletes the dependent profiles it owns, even if they were shared.
* Doctors & Clinics: only DEMO providers are loaded (no real doctors; OSM
  import is offline and not run). Verification is a manual staff process —
  no registry integration. No email/push notifications for appointment status
  or new messages; no document sharing with doctors; no payments. Appointment
  concurrency relies on SQLite's single writer and a same-start unique index
  (see *Appointments*); production needs PostgreSQL. Slots at working hours
  crossing midnight are not supported.
* AI Health Assistant: tested only with mocked AI responses — no real AI
  request was made, so real answer quality is unverified. Urgent-symptom
  detection, intent detection and answer screening are keyword-based (English
  and Russian) and can miss phrasings or flag harmless text; they reduce risk
  but do not guarantee safe output. Prompt-injection defences are mitigations,
  not complete protection. Requests are synchronous (the page waits up to the
  timeout). Conversations are stored unencrypted in the database like other
  medical records. Document sharing and combining several family members'
  records in one request are not supported.
* Notifications: the scheduler must be started by cron/launchd/systemd (not
  automatic); e-mail delivery was tested only with mocked/in-memory backends;
  push is a placeholder; browser notifications remain medication-only and
  need an open tab; dose and appointment reminders can be up to one scheduler
  interval late; quiet hours affect only e-mail/push.
* Health Analytics: medication statistics cover the dose records that exist
  (Stage 5 creates them for the last 30 days and while the app is used);
  very long custom periods are capped at 3 years; charts are simple SVG
  without zoom; PDF charts plot readings in date order (not to scale in
  time); the PDF font depends on a system font being present (configurable).
* SQLite and the Django development server are for development; a production
  deployment needs a proper web server, HTTPS and a tile/geodata provider.

## Principles

- Each user sees only their own data and family profiles shared with consent.
- Recognised prescriptions and lab values are always reviewed by the user;
  the system never guesses a medicine name or dose.
- No diagnoses, no dosing advice.
- Medical data is never sent to external AI services without explicit consent.
- Demo data is always labelled **DEMO**.
- No claims of HIPAA/GDPR compliance without a real assessment.
