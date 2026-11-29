# MandateOps — AI-Powered Legal Compliance & Execution Platform

## Project Overview

**MandateOps** is a full-stack legal compliance and execution platform built to ingest court judgment PDFs, extract actionable government directives using a three-pass LLM and deterministic rules pipeline, route extracted obligations through human-in-the-loop (HITL) verification, and track execution through evidence submission, deadline amendments, and automated escalations.

The current implementation is configured for **Government of Karnataka / Indian High Court** workflows, including Karnataka gazetted holiday calendars, regional department/designation mappings, and NIC SMTP alerting.

---

## Key Features

- **PDF Ingestion & Deduplication:** Accepts PDF uploads up to 50 MB, validates `%PDF-` magic bytes, and enforces per-department SHA-256 deduplication.
- **Hybrid Digital + OCR Extraction:** Extracts text natively via PyMuPDF (`fitz`) and falls back to Tesseract OCR (`kan+eng` at 300 DPI) when extracted text falls below 100 characters per page.
- **Three-Pass Structured LLM Extraction:** Isolates case metadata, party mappings, and operative directives using Groq (`openai/gpt-oss-120b`) with strict JSON parsing, prayer-clause filtering, fuzzy deduplication, and retry/backoff.
- **Deterministic Legal Rules & Risk Engine:** Computes compliance deadlines from natural-language time expressions (e.g., `forthwith`, `within X working days`, `within X weeks/months`) using holiday-aware arithmetic and assigns risk levels (`OVERDUE`, `CRITICAL`, `DUE_SOON`, `WATCH`, `COMPLIANT`, `ARCHIVED_UNVERIFIED`).
- **Human-in-the-Loop (HITL) Verification:** Extracted directives enter `PENDING_REVIEW` for reviewer verification, field-level acceptance, or re-extraction before becoming active execution tasks.
- **Evidence & Deadline Amendment Workflows:** Officers submit compliance evidence PDFs and deadline amendment requests; reviewers approve or reject submissions with full state-transition enforcement.
- **Automated Reminders & Escalations:** Background worker polls active directives at configurable milestones (`30, 14, 7, 3, 0` days) with SHA-256 idempotency keys, retry backoff, and role-based escalations via SMTP.
- **Accountability Reporting & Audit Trail:** Immutable audit log (`audit_logs`) and department-scoped CSV and PDF accountability exports.

---

## Technology Stack

| Layer | Technologies |
| --- | --- |
| **Backend** | Python 3.11+, FastAPI `0.115.0`, Uvicorn `0.30.6`, Pydantic `2.8.2`, `pydantic-settings` `2.4.0` |
| **Database & ORM** | PostgreSQL, async SQLAlchemy `2.0.35`, `asyncpg` `0.29.0`, Alembic `1.13.2` |
| **Document Processing** | PyMuPDF (`fitz` `1.24.10`), `pytesseract` `0.3.13` (Tesseract OCR `kan+eng`), `python-dateutil` |
| **LLM Integration** | `groq` `1.7.0` SDK (`openai/gpt-oss-120b`, JSON mode, `temperature=0.1`) |
| **Auth & Security** | `python-jose` `3.3.0` (HS256 JWT), PBKDF2-HMAC-SHA256 password hashing (600,000 iterations) |
| **Frontend** | React `18.3.1`, TypeScript `5.9.2`, Vite `5.4.19`, Tailwind CSS `3.4.17`, TanStack React Query `5.85.0`, React Router DOM `6.30.1`, Recharts `2.15.4`, Framer Motion `12.23.12` |
| **Testing & Tooling** | `pytest` `8.3.2`, `pytest-asyncio` `0.23.8`, ESLint, Prettier, Docker |

---

## System Architecture

```text
┌────────────────────┐      HTTP/JWT (REST)      ┌──────────────────────────────────┐
│  React + TS UI     │ ─────────────────────────► │  FastAPI Application             │
│  (Vite + Tailwind) │                            │  - /api/auth, /api/upload        │
└────────────────────┘                            │  - /api/cases, /api/directives   │
                                                  │  - /api/compliance, /api/dashboard│
                                                  │  - /api/audit                    │
                                                  └───────────────┬──────────────────┘
                                                                  │
                    ┌─────────────────────────────────────────────┼────────────────────┐
                    ▼                                             ▼                    ▼
        ┌───────────────────────┐                     ┌───────────────────────┐  ┌──────────────┐
        │ PostgreSQL (Async)    │                     │ In-Process Workers    │  │ Local PDF    │
        │ - cases, directives   │                     │ - processing_worker   │  │ Storage      │
        │ - extraction_runs     │                     │ - reminder_worker     │  └──────────────┘
        │ - reminder_deliveries │                     └──────────┬────────────┘
        │ - audit_logs          │                                │
        └───────────────────────┘               ┌────────────────┴────────────────┐
                                                ▼                                 ▼
                                    ┌───────────────────────┐         ┌───────────────────────┐
                                    │ Document + AI Pipeline│         │ NIC SMTP Connector    │
                                    │ PyMuPDF / Tesseract   │         │ Milestone & Escalation│
                                    │ Groq API + Rules      │         │ Email Alerts          │
                                    └───────────────────────┘         └───────────────────────┘
```

The FastAPI `lifespan` manager launches two in-process `asyncio` background loops:
1. **`processing_worker_loop`:** Recovers and executes queued `ExtractionRun` jobs.
2. **`reminder_worker_loop`:** Evaluates active directives against deadline milestones and dispatches deduplicated SMTP reminders and escalations.

---

## Three-Pass LLM Extraction Pipeline

Implemented in `backend/app/services/llm_extraction_service.py` and orchestrated by `backend/app/services/processing_pipeline.py`:

1. **Pass 1 — Metadata & Party Resolution (`extract_case_metadata`):**
   - Sends the first `3,000` characters (`_PASS1_CHARS`) of the judgment to Groq (`openai/gpt-oss-120b`) in JSON mode.
   - Extracts `case_number`, `court_name`, `order_date`, `subject_matter`, and a `parties` dictionary mapping respondent references (e.g., `R1`, `1st respondent`) to full official designations.
2. **Pass 2 — Operative Directive Extraction (`extract_directives`):**
   - `_detect_operative_section` scans for explicit `ORDER` / `FINAL ORDER` / `OPERATIVE PORTION` headers; if none are found, it falls back to the last 20% of the document/pages (capped at `12,000` characters, `_PASS2_CHARS`).
   - Prompts Groq to extract only operative directives, filters out petitioner prayer clauses (`_PRAYER_SIGNALS`), normalizes `source_paragraph` to `Page X, Para Y`, and fuzzy-deduplicates near-identical directives (`SequenceMatcher` ratio `>= 0.85`).
3. **Pass 3 — Normalization & Ownership Mapping (`map_responsibilities`):**
   - Resolves `responsible_party_description` against `backend/app/utils/org_mapping.py` (priority-ordered keyword table).
   - Flags private entities and judicial officers as non-enforceable (`is_enforceable=False`, `owner_designation="Needs Manual Assignment"`) and caps confidence scores (`<= 0.85` when assumptions or unresolved owners exist; `<= 0.95` overall).

All Groq calls use 3-attempt exponential backoff (`2 ** attempt` seconds), strict JSON parsing (`_parse_json_strict`), and audit-log entries per pass.

---

## Document Ingestion and OCR Workflow

1. `POST /api/upload` validates `application/pdf` content type, `50 MB` size limit, and `%PDF-` header.
2. Computes SHA-256 digest and rejects duplicate PDFs within the same department (`409 Conflict`).
3. Persists the PDF to `STORAGE_PATH`, creates a `Case` (`PROCESSING`) and an `ExtractionRun` (`queued`), and schedules `process_case_async`.
4. `extract_text_from_pdf` (`backend/app/services/ocr_service.py`) extracts per-page text with PyMuPDF. If total extracted text is `< 100 * pages`, it renders each page at `300 DPI` and runs Tesseract OCR (`lang="kan+eng"`), falling back to PyMuPDF output if Tesseract fails.

---

## Human-in-the-Loop Verification

- Newly extracted directives are persisted with `status = PENDING_REVIEW` and `requires_human_review` flags (triggered by low confidence `< 0.85`, missing `order_date`, fallback section detection, or unresolved deadlines/owners).
- Reviewers inspect extracted fields alongside the source PDF (`GET /api/cases/{case_id}/review`), trigger re-extraction (`POST /api/cases/{case_id}/extraction-runs/reprocess`), accept specific run fields (`POST /api/cases/{case_id}/extraction-runs/{run_id}/accept-field`), and verify the case (`POST /api/cases/{case_id}/verify`).
- During execution, officers cannot mark a directive `COMPLIED` directly; they submit compliance evidence PDFs (`POST /api/compliance/directives/{directive_id}/evidence`) which reviewers approve or reject (`POST /api/compliance/evidence/{evidence_id}/decision`).

---

## Deterministic Rules and Risk Calculation

- **Deadline Engine (`backend/app/services/rules_engine.py`):** Pure deterministic parser (no LLM calls) handling expressions such as `forthwith` (3 working days), `expeditiously` (15 working days), `within X working days/days/weeks/months`, `from receipt of copy`, `by <date>`, and `till further orders`. Uses `HolidayCalendar` (`backend/app/utils/holidays.py`) to skip Sundays and Karnataka/national gazetted holidays.
- **Risk Calculator (`backend/app/services/risk_calculator.py`):** Assigns `OVERDUE` (past due within 90 days), `CRITICAL` (`<= 3` days), `DUE_SOON` (`<= 14` days), `WATCH` (`<= 30` days, missing deadline, or `> 90` days overdue), `COMPLIANT` (`> 30` days), or `ARCHIVED_UNVERIFIED` (`> 365` days past deadline and still `PENDING_REVIEW`).

---

## Backend API and Database

### Key API Route Groups
- **Auth (`/api/auth`):** `POST /login`, `GET /me`
- **Upload (`/api/upload`):** `POST /upload`
- **Cases (`/api/cases`):** `GET /{case_id}`, `GET /{case_id}/pdf`, `GET /{case_id}/status`, `GET /{case_id}/review`, `POST /{case_id}/verify`, `GET /{case_id}/extraction-runs`, `POST /{case_id}/extraction-runs/reprocess`, `POST /{case_id}/extraction-runs/{run_id}/accept-field`
- **Directives (`/api/directives`):** `POST /{directive_id}/update-status`
- **Compliance (`/api/compliance`):** Evidence submission, listing, PDF retrieval, and review decisions; deadline amendment requests, history, and review decisions
- **Dashboard (`/api/dashboard`):** `GET /summary`, `GET /directives`, `GET /accountability`, `GET /accountability/export.csv`, `GET /accountability/export.pdf`
- **Audit & Health:** `GET /api/audit/{record_id}`, `GET /health`, `GET /healthz`

### Database Migrations
Managed via Alembic (`backend/alembic/versions/`):
- `0001_initial.py`: Core `users`, `cases`, `directives`, `audit_logs` tables.
- `0002_compliance_controls.py`: Evidence submissions/decisions and deadline amendments.
- `0003_extraction_reminders.py`: `extraction_runs` and `reminder_deliveries` operational tables.

---

## Security and Role-Based Access Control

- **Authentication:** HS256 JWT bearer tokens (`8`-hour expiry) and PBKDF2-HMAC-SHA256 password hashing with constant-time `hmac.compare_digest` verification.
- **RBAC Roles (`UserRole`):**
  - `uploader`: Uploads judgment PDFs and views own uploaded cases.
  - `reviewer`: Reviews/verifies extracted directives, approves/rejects compliance evidence and deadline amendments within their department.
  - `officer`: Executes directives assigned to their department, submits evidence PDFs, and requests deadline amendments.
  - `admin`: Cross-department access, user/case administration, and all review/upload capabilities.
- **Auditability:** State transitions, LLM passes, OCR completion, and compliance decisions are recorded in `audit_logs`.

---

## Testing

Backend unit tests live in `backend/tests/` and use `pytest` and `pytest-asyncio` (with mocked/fake DB sessions for unit isolation):
- `test_ocr_service.py`: PyMuPDF digital text extraction.
- `test_rules_engine.py`: Deterministic deadline parsing and holiday arithmetic.
- `test_risk_calculator.py`: Risk tier classification.
- `test_org_mapping.py`: Priority-based designation resolution.
- `test_compliance_security.py`: Password hashing and directive lifecycle RBAC/state guards.
- `test_prompt2_features.py`: Extraction, accountability reporting, and compliance feature tests.

Run backend tests from `backend/`:

```powershell
python -m pytest
```

Frontend type-checking, build, and linting from `frontend/`:

```powershell
npm run build
npm run lint
```

---

## Local Setup and Installation

### Prerequisites
- **Python 3.11+**
- **Node.js 20+**
- **PostgreSQL**
- **Tesseract OCR** with English and Kannada language packs (`tesseract-ocr`, `tesseract-ocr-kan`) for scanned PDF fallback

### Backend Setup

```powershell
Set-Location .\backend
python -m pip install -r .\requirements.txt
$env:DATABASE_URL = "postgresql+asyncpg://user:password@localhost:5432/mandateops"
$env:JWT_SECRET = "<strong-random-secret>"
$env:LLM_API_KEY = "<your-groq-api-key>"
python -m alembic upgrade head
```

Seed sample users and baseline records (requires unique passwords of at least 12 characters):

```powershell
$env:SEED_REVIEWER_PASSWORD = "<unique-reviewer-password>"
$env:SEED_OFFICER_PASSWORD = "<unique-officer-password>"
$env:SEED_ADMIN_PASSWORD = "<unique-admin-password>"
python .\seed.py
```

Seeded login accounts: `reviewer@karnataka.gov.in`, `officer@karnataka.gov.in`, and `admin@karnataka.gov.in` (plus the inactive `system@aadeshpaalan` audit actor). To rotate or provision any active user's password interactively:

```powershell
python .\provision_user.py
```

Start the API server:

```powershell
python -m uvicorn app.main:app --reload
```

### Frontend Setup

```powershell
Set-Location .\frontend
npm install
$env:VITE_API_BASE_URL = "http://localhost:8000"
npm run dev
```

---

## Environment Variables

| Variable | Required | Default / Notes |
| --- | --- | --- |
| `DATABASE_URL` | Yes | Async PostgreSQL URL (`postgresql+asyncpg://...`) |
| `JWT_SECRET` | Yes | Strong secret for HS256 JWT signing |
| `LLM_API_KEY` | Yes (for extraction) | Checked by `processing_pipeline.py` before running LLM passes |
| `GROQ_API_KEY` | Optional | Overrides `LLM_API_KEY` when calling Groq if both are set |
| `STORAGE_PATH` | No | `/app/storage/judgments` |
| `DASHBOARD_BASE_URL` | No | `http://localhost:5173` (CORS + reminder links) |
| `FRONTEND_URL` | No | Additional allowed CORS origin |
| `NIC_SMTP_HOST`, `NIC_SMTP_PORT`, `NIC_SMTP_USER`, `NIC_SMTP_PASS` | No | Required for SMTP reminder/escalation delivery |
| `REMINDER_POLL_INTERVAL_SECONDS` | No | `300` |
| `REMINDER_ESCALATION_AFTER_DAYS` | No | `3` |
| `REMINDER_ESCALATION_ROLES` | No | `reviewer,admin` |
| `REMINDER_MAX_ATTEMPTS` | No | `3` |
| `REMINDER_RETRY_BACKOFF_SECONDS` | No | `900` |
| `EXTRACTION_RECOVERY_INTERVAL_SECONDS` | No | `30` |
| `VITE_API_BASE_URL` | No (Frontend) | `http://localhost:8000` |

---

## Docker Deployment

Both `backend/Dockerfile` (Python 3.11-slim + `tesseract-ocr` + `tesseract-ocr-kan`) and `frontend/Dockerfile` (Node 20-alpine) are provided.

```powershell
# Backend image
docker build -t mandateops-backend .\backend
docker run -p 8000:8000 -e DATABASE_URL=... -e JWT_SECRET=... -e LLM_API_KEY=... mandateops-backend

# Frontend image
docker build -t mandateops-frontend .\frontend
docker run -p 5173:5173 -e VITE_API_BASE_URL=http://localhost:8000 mandateops-frontend
```

`backend/railway.json` and `backend/Procfile` are also included for PaaS deployment (`alembic upgrade head && python seed.py && uvicorn app.main:app --host 0.0.0.0 --port $PORT`).

---

## Future Improvements

- **Unified LLM Provider Configuration & Schema Validation:** Consolidate `LLM_API_KEY` / `GROQ_API_KEY` handling, remove unused dependencies (`google-generativeai`, `APScheduler`) from `requirements.txt`, and validate LLM outputs with Pydantic models.
- **Extraction Evaluation & Integration Testing:** Add a labeled judgment benchmark suite to measure Pass 1/Pass 2 precision and recall, plus FastAPI `AsyncClient` + PostgreSQL integration tests and frontend automated tests.
- **Multi-Jurisdiction & Connector Extensibility:** Externalize department/designation mappings and holiday calendars into configurable tenant tables, and add webhook/Slack connectors alongside SMTP alerting.
