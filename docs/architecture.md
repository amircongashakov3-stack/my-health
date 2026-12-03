# MY HEALTH — Architecture (Stage 1)

## Decisions

| Area | Decision | Reason |
|---|---|---|
| Backend | Django 5.2 + Django REST Framework | One framework for web pages and the API |
| Database | One SQLite file (`backend/db.sqlite3`), Django ORM + migrations | Simple, no server; can move to PostgreSQL later only with owner approval |
| Frontend | Django Templates + HTML/CSS/vanilla JS | No Node.js build step |
| Users | Custom `accounts.User` (unique email) from day one | Avoids a hard migration when profile fields are added |
| API | Versioned under `/api/v1/`, authenticated by default | Same API will serve the Flutter apps |
| Secrets | Environment variables via `backend/.env` | No secrets in code or Git |
| AI / OCR | Separate service classes in `apps/ai_assistant` (Stage 6) | Can be connected later; reports "not connected" without keys |

## Apps

All apps live in `backend/apps/` and are registered as `apps.<name>`.

- `core` — landing page, base layout, context processor, `/api/v1/status/`
- `accounts`, `health`, `prescriptions`, `medicines`, `pharmacies`,
  `reminders`, `family`, `reports`, `emergency`, `ai_assistant`

## Front-end

- `templates/base.html` — shared document shell (header/footer blocks, toasts)
- `templates/includes/` — reusable partials (header, inline SVG icons)
- `static/css/main.css` — design tokens (colours, radius, shadows) and components
- `static/js/main.js` — navigation, reveal animations, `MyHealth.api()` fetch
  helper that sends the CSRF token

## Security baseline

- CSRF middleware on, session cookie HttpOnly, `X-Frame-Options: DENY`,
  `nosniff`, same-origin referrer policy.
- Secure cookies and SSL redirect when `DJANGO_DEBUG` is off.
- Password minimum length 10 plus Django's standard validators.
- Upload size limit from `MAX_UPLOAD_SIZE_MB`; per-field file validation is
  added with the modules that accept uploads.
