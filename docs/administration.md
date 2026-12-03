# MY HEALTH — Administration (Stage 15)

Dedicated administration dashboard at **`/management/`** (app `apps/platform_admin`), REST API at
**`/api/v1/management/`**, user support at **`/app/support/`**. Django Admin (`/admin/`) stays, but only
for active superusers.

## 1. Setting up administrators

```bash
cd backend
../.venv/bin/python manage.py migrate
../.venv/bin/python manage.py init_admin_roles      # idempotent: creates/updates the role groups only
../.venv/bin/python manage.py createsuperuser       # first Super Admin — YOU choose the password
```

No accounts, passwords or role memberships are ever created automatically. Further roles are
assigned by a Super Admin (or an Administrator, within limits) on *Users → account → Administrative
roles*, which requires a reason and the assigner's own password.

**Production requirement (not implemented):** privileged accounts should use multi-factor
authentication (e.g. TOTP/WebAuthn at the identity provider or a Django MFA package). MY HEALTH has
**no MFA** today; sensitive actions require re-entering the password instead.

## 2. Roles and permission matrix

Roles are Django groups (`MY HEALTH · <role>`); capabilities are Django permissions
`platform_admin.<capability>`. Super Admin = Django `is_superuser`.

| Capability | Super Admin | Administrator | Medical Moderator | Support Manager | Content Manager | Analyst | Security Auditor |
|---|---|---|---|---|---|---|---|
| view_dashboard | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| view_users | ✓ | ✓ | | ✓ | | | ✓ |
| manage_users (suspend, reactivate, end sessions) | ✓ | ✓ | | | | | |
| manage_roles | ✓ | ✓ | | | | | |
| manage_providers (applications, verification, doctor/clinic directory) | ✓ | ✓ | ✓ | | | | |
| moderate_content | ✓ | ✓ | ✓ | | | | |
| manage_directory (pharmacies, sources, reports) | ✓ | ✓ | | | ✓ | | |
| manage_catalog (medicine catalog, specialties) | ✓ | ✓ | ✓ | | | | |
| manage_geography | ✓ | ✓ | | | ✓ | | |
| handle_tickets | ✓ | ✓ | | ✓ | | | |
| manage_announcements | ✓ | ✓ | | | ✓ | | |
| view_notifications_ops | ✓ | ✓ | | | | ✓ | |
| retry_notifications | ✓ | ✓ | | | | | |
| view_ai_ops | ✓ | ✓ | | | | ✓ | |
| view_analytics | ✓ | ✓ | | | | ✓ | |
| view_audit | ✓ | ✓ | | | | | ✓ |
| export_audit | ✓ | ✓ | | | | | ✓ |
| view_config | ✓ | ✓ | | | | | ✓ |
| manage_feature_flags | ✓ | ✓ | | | | | |
| view_translations | ✓ | ✓ | ✓ | | ✓ | | |

Rules (enforced server-side in `apps/platform_admin/services.py`, re-checked on every request):

* deny by default — only active, non-family-profile accounts with the capability;
* nobody changes their own roles or account status in administration;
* roles are granted/removed only if the role's capabilities ⊆ the assigner's capabilities;
  Administrator and Super Admin only by a Super Admin;
* only a Super Admin changes a Super Admin account;
* the last active Super Admin cannot be suspended or lose the role (also in Django Admin);
* provider accounts (patient-facing doctors) cannot hold administrative roles — use a separate account;
* revoking a role takes effect on the next request; suspending an account deletes all its sessions;
* every change is written to the audit log (actor, target, reason).

**No role opens patients' medical records.** Capabilities give operational data only.

## 3. Workflows

* **Users** — list with search, status, role, country/city and registration-date filters; non-medical
  details; *Suspend* (reason + password; ends all sessions immediately; records kept), *Reactivate*,
  *End all sessions*, *Administrative roles*. No passwords, hashes, tokens or session keys are shown;
  no impersonation; no permanent deletion; family profiles are not listed.
* **Provider verification** — application states: pending → under review → approved / rejected /
  expired; approved → suspended → approved (reinstate). Reason required; the deciding administrator and
  time are stored. *Approval gives provider ACCESS only*; "verified" is a separate, documented
  verification record (method + reference). DEMO entries can never be verified. No real-world identity
  or licence check exists yet; real provider activation stays disabled until a future stage.
* **Doctors / clinics / pharmacies / specialties** — hide or show (nothing is deleted), with reason.
* **Moderation** — reviews: publish/restore or hide, with reason; the review text and rating are never
  edited; the patient is never shown. Reported directory information: corrected / dismissed.
* **Medical catalog** — product status (active / inactive / withdrawn) needs a source reference and a
  reason and is marked `pending_medical_review` in the audit log. Patients' prescriptions and medicines
  are never changed (they keep their own copied text); no automatic substitution (Stage 8 rules intact).
* **Countries & cities** — activate/deactivate (users keep their saved place), city time zone; coverage
  per city (accounts &lt;5 suppressed).
* **Support tickets** — users open requests (5/day) at *Support*; statuses open → in progress →
  waiting for user → resolved → closed (reopen allowed). Staff replies vs. **internal notes** (never shown to
  the requester, enforced by a DB constraint and every view/API). No attachments; medical records are never
  attached; support is not medical advice or an emergency service.
* **Announcements** — English text required, Russian/Tajik optional (fallback English); audience: all,
  patients, providers, one country, one interface language (never medical criteria). Draft → preview →
  *Publish now* or *Confirm schedule* (password). Scheduled ones are published by `run_notifications`
  (cron still not configured — Stage 17). Published/scheduled announcements cannot be edited.
* **Notifications** — aggregate delivery statistics, error categories, scheduler last run. *Retry* only
  re-queues FAILED deliveries with a temporary transport error whose notification has not expired; the
  scheduler re-checks preferences, access and consent. E-mail stays mocked, push a placeholder.
* **AI operations** — counts, success/failure, safe error categories, average duration, tokens,
  provider-side rate limiting, configured provider/model and whether a key is set. Never prompts,
  requests, answers, conversations, context payloads or keys. Prompts cannot be edited.
* **Feature flags** — optional modules only: `ai_assistant`, `pharmacy_finder`, `medicine_alternatives`,
  `doctors_directory`, `support_tickets` (default ON). Disabled modules return 503 on web and API;
  data is kept. Authentication, permissions, consent, safety and audit logging cannot be disabled.
* **Translations** — read-only coverage per language, missing entries, medical glossary.

## 4. Metric definitions

Shown next to every number on the dashboard (`apps/platform_admin/stats.py → DEFINITIONS`):
registered users = people (family profiles excluded); active = not suspended and signed in during the
last 30 days; suspended = `is_active = False`; new = joined in the last 30 days; directory counts exclude
hidden entries and show DEMO separately; "verified doctors" = real (non-DEMO) entries with an active
verification record; applications = pending + under review; open tickets = not resolved/closed; AI
requests = metadata rows of the last 30 days. Analytics groups smaller than 5 are shown as "&lt;5".
"Accounts by last sign-in month" is a lower bound (only the last sign-in is stored).

## 5. Medical privacy boundaries

Not reachable through `/management/`, its API, global search, audit views/exports, or Django Admin:
prescriptions, lab results, measurements, medication intake, medical documents, family medical data,
AI conversations, doctor–patient conversations, private exports. Django Admin no longer registers
appointments (patient + reason), family members, family access or invitations, and hides the patient,
appointment and reporters on reviews and the owner on AI metadata. There is no break-glass access.

**Limits of application-level controls:** anyone with direct access to the server, the SQLite file,
`private_media/`, backups or environment variables can read all stored data (it is not encrypted at
rest) and can change the audit log. These controls only govern what the web application and its API
allow.

## 6. Audit log

Security and administrative events reuse `core.AuditLog` (new actions: admin_access, admin_denied,
role_change, account_status, sessions_revoked, moderation, directory_change, config_change,
announcement, support_ticket, admin_export, notification_retry). Views and CSV exports show only
whitelisted metadata keys (no medical values, request bodies or secrets); CSV cells are protected
against formula injection. The application offers no way to edit or delete events. Not cryptographically
sealed; no automatic retention/expiry yet.

## 7. Security controls

Session auth + CSRF on all forms and API POSTs; GET/POST only (PUT 405); explicit field reading (no mass
assignment); object lookups through filtered querysets (404 for others' tickets); output escaped by
Django templates; safe redirects (`next` restricted); rate limits (30 administrative actions/minute per
administrator, 5 wrong re-authentication passwords per 15 minutes, 5 tickets/day, 10 directory
reports/day); recent re-authentication (password) for suspension, reactivation, role changes, feature
flags and publishing announcements. No web terminal, SQL, shell, file browsing or source-file editing.
No GDPR/HIPAA compliance is claimed.
