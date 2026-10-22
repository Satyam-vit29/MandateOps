# AadeshPaalan

Court judgment compliance execution system (Karnataka Govt). This repository contains:
- `backend/`: FastAPI + async SQLAlchemy + Alembic + OCR/LLM extraction services
- `frontend/`: React 18 + TypeScript + Tailwind + React Query + React Router v6

## Prerequisites
- PostgreSQL (the backend database)
- Python 3.11+
- Node.js 20+ (for the frontend)

## Configure environment
Configure `DATABASE_URL` (PostgreSQL), a strong `JWT_SECRET`, and storage settings for the backend. Add the LLM/OCR and NIC SMTP settings needed for those optional integrations. Never use placeholder JWT secrets in a deployed environment.

## Database and account setup
Install backend dependencies, configure `DATABASE_URL` and `JWT_SECRET`, then apply Alembic migrations before starting the API:

```powershell
Set-Location .\backend
python -m pip install -r .\requirements.txt
$env:DATABASE_URL = "postgresql+asyncpg://..."
$env:JWT_SECRET = "<strong secret>"
python -m alembic upgrade head
```

The migration expects the PostgreSQL schema created by `0001_initial`. It stops if the identifier columns are not UUIDs or if existing user emails collide ignoring case. Review and resolve those conditions through a separately approved data-maintenance process before retrying; the migration does not normalize email addresses.

Existing accounts have no usable password until provisioned. To create the sample users or provision a sample account whose password hash is empty, set the required passwords to unique values of at least 12 characters, then run:

```powershell
$env:SEED_REVIEWER_PASSWORD = "<unique reviewer password>"
$env:SEED_OFFICER_PASSWORD = "<unique officer password>"
$env:SEED_ADMIN_PASSWORD = "<unique admin password>"
python .\seed.py
```

Seeded login emails are `reviewer@karnataka.gov.in`, `officer@karnataka.gov.in`, and `admin@karnataka.gov.in`. Login requires the corresponding password; email alone is not sufficient. Existing non-empty password hashes are not overwritten by seeding. Do not reuse sample credentials in production.
The seed command leaves existing case/directive records intact and does not add duplicate sample records on reruns.

To provision or rotate a password for any existing active account, run `python .\provision_user.py` from `backend`; the password is entered interactively and is never passed as a command-line argument.

## Local run (without Docker)
Backend (after installing dependencies and applying migrations as above):

```powershell
Set-Location .\backend
python -m uvicorn app.main:app --reload
```

Frontend:

```powershell
Set-Location .\frontend
npm install
$env:VITE_API_BASE_URL = "http://localhost:8000"
npm run dev
```

Backend settings read `DATABASE_URL`, `JWT_SECRET`, optional `STORAGE_PATH`, `LLM_API_KEY`, `GROQ_API_KEY`, `NIC_SMTP_HOST`, `NIC_SMTP_PORT`, `NIC_SMTP_USER`, and `NIC_SMTP_PASS`. `DASHBOARD_BASE_URL` and `FRONTEND_URL` configure allowed browser origins.

The API runs the extraction recovery worker and deadline reminder scheduler in-process. Reminder delivery requires the seeded inactive `system@aadeshpaalan` audit actor, SMTP configuration, and active officer accounts; escalations default to reviewers and administrators in the relevant department. Configure `REMINDER_POLL_INTERVAL_SECONDS`, `REMINDER_ESCALATION_AFTER_DAYS`, `REMINDER_ESCALATION_ROLES`, `REMINDER_MAX_ATTEMPTS`, `REMINDER_RETRY_BACKOFF_SECONDS`, and `EXTRACTION_RECOVERY_INTERVAL_SECONDS` to tune scheduling. Dashboard CSV/PDF exports use the same role and department scope as the signed-in user and include an as-of timestamp.
