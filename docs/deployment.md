# MY HEALTH — production deployment guide (Stage 17)

Status: **prepared, not deployed.** No hosting, domain or certificate exists yet. Everything below uses
placeholders (`health.example.org`). Nothing here claims capacity, HIPAA/GDPR compliance or active
encryption at rest.

## 1. Architecture

```
Internet ─► Nginx :80/:443 (TLS, static, avatars)  ──frontend net──►  web: Gunicorn + Django :8000
                                                                        │   (no published port)
                     backend net (internal, no internet) ───────────────┤
                       db: PostgreSQL 17 (no published port)            │
                       clamav: clamd :3310 (+ egress only for freshclam updates)
                       scheduler: run_notifications --loop (every 60 s)
                       backup: backup_create every 24 h
Volumes: pgdata · private-media (web + backup only, never Nginx) · media (avatars) · static · backups · clamav-db
```

Files: `Dockerfile`, `.dockerignore`, `compose.yaml` (stack; local smoke test on 127.0.0.1:8080),
`compose.prod.yaml` (HTTPS, limits), `deploy/docker/entrypoint.sh` (roles: web, scheduler, backup, migrate,
manage), `deploy/gunicorn.conf.py`, `deploy/nginx/*.template`, `deploy/systemd/*` (non-Docker alternative),
`deploy/scripts/sqlite_to_postgres.sh`.

Containers: application code is root-owned and read-only (`read_only: true`), the app runs as uid 10001,
all Linux capabilities dropped, `no-new-privileges`. Secrets are Docker secrets (`/run/secrets/*`, read through
`*_FILE` variables) — never in the image, never in `compose.yaml`. `.dockerignore` keeps `.env`, databases,
`media/`, `private_media/` and `backups/` out of the build context.

## 2. First installation (server with Docker Compose v2.24+)

```bash
mkdir -p secrets && chmod 700 secrets
python3 -c "import secrets; print(secrets.token_urlsafe(60))" > secrets/django_secret_key.txt
python3 -c "import secrets; print(secrets.token_urlsafe(32))" > secrets/db_password.txt
python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())" > secrets/mfa_encryption_keys.txt
python3 -c "import base64,os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())" > secrets/backup_encryption_keys.txt
chmod 600 secrets/*.txt
cp backend/.env.example .env.production   # set DJANGO_ALLOWED_HOSTS, DJANGO_CSRF_TRUSTED_ORIGINS, DJANGO_DEBUG=False
chmod 600 .env.production
docker compose build
docker compose run --rm web migrate
docker compose run --rm web manage createsuperuser     # then enrol MFA at first admin sign-in
```

Store a copy of `mfa_encryption_keys.txt` and `backup_encryption_keys.txt` **offline, separately from the
backups** (password manager / sealed envelope). Losing the backup key makes every backup unreadable; losing
the MFA key forces every user to re-enrol.

Required variables (startup fails without them when `DJANGO_PRODUCTION=true`): `DJANGO_SECRET_KEY` (≥ 50
chars, not a placeholder), `DJANGO_ALLOWED_HOSTS` (no `*`), `DJANGO_CSRF_TRUSTED_ORIGINS` (https only),
`MFA_ENCRYPTION_KEYS`. The web container also runs `check --deploy --fail-level ERROR` before Gunicorn.

## 3. HTTPS (Let's Encrypt) — only once a real domain exists

1. Point the domain's DNS A/AAAA record to the server. Open ports 80 and 443 only.
2. Obtain the first certificate with the webroot method (Nginx serves `/.well-known/acme-challenge/` from
   `/var/www/certbot`):
   ```bash
   sudo mkdir -p /var/www/certbot
   sudo certbot certonly --webroot -w /var/www/certbot -d health.example.org --email ops@example.org --agree-tos
   ```
   (Before the HTTPS server block can start, either run certbot `--standalone` once with Nginx stopped, or
   start Nginx with the HTTP-only local template.)
3. Start production: `MYHEALTH_DOMAIN=health.example.org docker compose -f compose.yaml -f compose.prod.yaml up -d`.
4. Renewal: certbot's systemd timer renews automatically; add a deploy hook to reload Nginx:
   `/etc/letsencrypt/renewal-hooks/deploy/reload-nginx.sh` → `docker compose exec nginx nginx -s reload`.
   Test with `sudo certbot renew --dry-run`.
5. Verify: `curl -I http://health.example.org` → 301 to https; SSL Labs rating; HSTS present.
   HSTS preload stays off until the domain owner decides (irreversible for months).

Nginx: TLS 1.2/1.3, HSTS, nosniff, frame denial, 12 MB body limit, 75 s proxy read timeout (Gunicorn 60 s),
request buffering, unknown hosts dropped (`444`, TLS handshake rejected), `X-Real-IP` overwritten (Django
trusts it only from `TRUSTED_PROXY_CIDRS`), `/private_media/` and dotfiles → 404. Django adds CSP and the
rest of its headers to application responses.

## 4. SQLite → PostgreSQL migration

Stop the application (no writes), then from `backend/`:

```bash
SQLITE=/path/to/db.sqlite3 DB_ENGINE=postgresql DB_NAME=myhealth DB_USER=myhealth DB_PASSWORD_FILE=... \
DB_HOST=... sh ../deploy/scripts/sqlite_to_postgres.sh
```

Steps: (1) integrity-checked copy of the SQLite file into `../backups/db-before-postgres-<UTC>.sqlite3`
(override with `BACKUP_TO`) and a private working copy — the original is opened read-only; (2) refuses a
non-empty target; (3) `migrate`; (4) `dumpdata` in **XML** (Django's JSON fixtures round timestamps to
milliseconds) with natural keys for content types/permissions, primary keys preserved, sessions excluded
(users sign in again); (5) `loaddata` in one transaction (foreign keys checked at commit); (6) sequence reset,
then every sequence is checked to be past the highest imported id; (7) `backup_verify_db --source` compares
**row counts and SHA-256 checksums of every stored value in every table** (medical values included, never
printed).

Rollback: the SQLite file is unchanged — point `DB_ENGINE` back to `sqlite` (or restore the
`db-before-postgres-*.sqlite3` copy) and restart. Drop/recreate the PostgreSQL database before retrying.

Tested here: synthetic SQLite database (40 users, 3,000 measurements, family profiles, MFA, roles, catalog,
pharmacies, doctors, prescriptions and lab reports with files) → PostgreSQL 16.2: 87 tables, 17,846
records, all checksums identical; new rows insert correctly after the sequence reset.

## 5. Encrypted backups and restore

`manage.py backup_create` (compose service `backup`, every 24 h; systemd: `myhealth-backup.timer`, 02:30 UTC):
consistent database snapshot (`pg_dump -Fc` using an exported snapshot / SQLite online backup) + `private_media`
+ `media` + `metadata.json` (version, migrations, per-table counts and checksums — no values, no secrets) →
`tar.gz` → AES-256-GCM in authenticated 1 MiB chunks (truncation, reordering and tampering are detected) →
`myhealth-YYYYMMDDTHHMMSSZ.mhb` (mode 0600, folder 0700) + `.sha256`. Plaintext staging is deleted after each
run; failures leave no partial file and are recorded in `last_backup.json` (shown in health checks).
Key: `BACKUP_ENCRYPTION_KEYS` (separate from all other keys; several allowed — the first encrypts, every
listed key can decrypt, so rotation = prepend a new key).

Retention: `manage.py backup_prune` lists backups older than `BACKUP_RETENTION_DAYS`; it deletes only with
`--confirm` and always keeps the newest 7. **Nothing is deleted automatically.**

Restore (never over live data):
```bash
python manage.py backup_restore /backups/myhealth-....mhb --into /srv/restore/2026-12-01   # empty folder
# SQLite backups are verified automatically. PostgreSQL:
createdb myhealth_restore_check
pg_restore --no-owner -d myhealth_restore_check /srv/restore/2026-12-01/database/db.pgdump
DB_NAME=myhealth_restore_check python manage.py backup_verify_db --metadata /srv/restore/2026-12-01/metadata.json
```
The command refuses targets inside the application or storage folders and non-empty folders. Disaster
recovery = restore into a new database + new `private_media` volume, verify, then switch the application to it.

Tested here: synthetic data on PostgreSQL → backup → restore into a new database → 87 tables / 17,847 records,
all checksums match; synthetic e-mail addresses and document bytes are absent from the encrypted file.

**Off-site requirement:** copy `*.mhb` + `.sha256` daily to storage in a different location/provider
(e.g. `rclone`/`restic` to object storage with object lock or versioning). The files are already encrypted;
the key must not be stored with them. Run a restore test at least monthly and after every upgrade.

## 6. Encryption at rest (requirement — NOT active in this repository)

The application encrypts MFA secrets and backups. The database, `private_media` and `media` are **not**
encrypted by the application. Before real medical data is stored, the server must use full-disk or volume
encryption:
* Linux: LUKS2 on the data volume (`cryptsetup luksFormat /dev/sdX`; Docker data-root and backup folder on it);
  key from a TPM or a remote unlock (Tang/Clevis) — never on the same disk unencrypted.
* Cloud: encrypted block storage with a customer-managed KMS key; encrypted managed PostgreSQL.
Verify with `lsblk -f` / `cryptsetup status` (or the cloud console) and record the evidence. Until then,
encryption at rest must be described as "not verified".

## 7. Malware scanning

Every upload (prescriptions, lab reports, family photos, profile photos) is sent to the local clamd **in memory,
before** it is parsed, stored, OCR'd or sent to AI. Infected → rejected + audit event `malware_blocked`
(signature name only). Scanner unreachable, timeout or unexpected reply → upload refused (**fail closed**;
production default `MALWARE_SCANNER=clamd`). The bytes never leave the private Docker network.
Signature updates: the `clamav/clamav` image runs `freshclam` (default 12×/day) and needs outbound HTTPS to
`database.clamav.net` (`egress` network). Health shows `malware_scanner: unavailable` if clamd stops; the first
start needs several minutes to download signatures. Test with the EICAR test file only.
Development (`DEBUG`) default is `off`; tests use a simulated clamd speaking the real protocol.

## 8. Scheduler

`run_notifications --loop --interval 60` (compose `scheduler`, systemd `myhealth-scheduler.service`). Runs
without the web server. One pass at a time (PostgreSQL advisory lock; file lock on SQLite) — a second
instance skips; a failed pass is logged (error type only) and retried on the next interval. Duplicate
prevention, quiet hours, time zones, family authorization, suspension checks, retries and scheduled
announcements are the existing Stage 12/15 scheduler logic. E-mail stays mocked; push is a placeholder.
Each pass is recorded in `JobRun`; health = `stale` if the last successful pass is older than
`SCHEDULER_MAX_AGE_MINUTES` (5).

## 9. Monitoring, logging, alerting

* `GET /healthz` (process alive) and `GET /readyz` (database reachable) return only `{"status": ...}` and work
  without the public host name — for Docker, Nginx and an external uptime monitor.
* `manage.py health_report [--json] [--only database|scheduler|backups]` — database, scheduler, backups,
  storage and free disk, virus scanner, AI connected or not, e-mail/push mode, notification deliveries (24 h);
  exit code 1 when something needs attention. Statuses and counts only.
* Admin → System shows the same, plus request count, 5xx count and p95 latency of the serving worker
  (in-memory, per Gunicorn worker, no URLs or users).
* Logs: stdout → Docker `json-file` rotation (10 MB × 5 per container) or journald. Gunicorn access log has
  method, path (no query string), status, size and duration. SQL logging is pinned to WARNING (parameters would
  contain medical values); AI/HTTP client libraries to WARNING; MFA codes, passwords, tokens and files are never
  logged.
* Suggested alerts (cron on the host, every 5 min: `docker compose exec -T web python manage.py health_report --json`):
  any `problems`; `/readyz` ≠ 200 for 2 min; disk < 15 %; backup older than 26 h; scanner unavailable;
  spikes of `login_throttled`, `mfa_failed`, `admin_denied`, `malware_blocked` audit events.

## 10. Incident response (outline)

1. Contain: block traffic at Nginx/firewall; stop the affected service; keep logs.
2. Rotate: `DJANGO_SECRET_KEY` (ends all sessions), DB password, AI/SMTP keys; MFA keys via `mfa.rotate_all()`
   after prepending a new key; backup key for future backups (old key kept offline to read old backups).
3. Assess with the audit log (who/what/when — no medical content) and server logs.
4. Restore from the last verified backup into a new environment if integrity is in doubt.
5. Notify affected people and authorities as required by the applicable law (legal advice needed — no
   compliance claim is made here). Record a post-incident review.

## 11. Remaining blockers before real users

| Blocker | Owner action |
|---|---|
| No hosting, domain, certificate | Buy/choose (approval required); follow §2–3 |
| Docker images never built or run here | Docker not installed on the development Mac: first `docker compose build` + smoke test on the target host |
| ClamAV, Nginx, Tesseract-in-container untested here | Not installable locally; verify on the target host (EICAR test, `nginx -t`) |
| PostgreSQL 17 (container) vs 16.2 (tested) | Run the test suite once against the production major version |
| Encryption at rest | §6 — set up and record evidence |
| Off-site backup copy + monthly restore test | §5 |
| Monitoring/alert delivery | Choose where alerts go (e-mail/SMS/on-call) |
| Real e-mail, push, AI credentials | Only after explicit approval (still mocked) |
| Legal: privacy policy, retention, medical disclaimers, translation review | Professional review |
| Load testing | Size `GUNICORN_WORKERS`, DB and limits from measurements, not assumptions |
| Independent security audit | Planned after Stage 18 |
