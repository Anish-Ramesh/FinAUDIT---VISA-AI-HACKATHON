# 🛡️ FinAUDIT — Agentic Platform for Privacy-Preserving Financial Data Governance and Compliance

> Audit financial datasets against six regulatory standards **without exposing a single record**.
> Deterministic rules decide every verdict, an agentic AI pipeline explains and fixes, and every report is cryptographically signed.

**Live demo:** https://visa-ai-problem-statement-3.onrender.com
(free hosting — the first visit after idle can take up to a minute to wake up)

**Stack:** FastAPI · LangGraph · DuckDB · pandas · Google Gemini · React 19 + Vite · Recharts · RSA-PSS / WebCrypto · SQLite · Apizie

---

## Contents

1. [What FinAUDIT does](#what-finaudit-does)
2. [Key features](#key-features)
3. [Architecture](#architecture)
4. [The web app, screen by screen](#the-web-app-screen-by-screen)
5. [Standards and rules](#standards-and-rules)
6. [Value detectors](#value-detectors)
7. [Agentic AI pipeline](#agentic-ai-pipeline)
8. [Trust: signatures, ledger and verification](#trust-signatures-ledger-and-verification)
9. [Command-line tool and CI/CD gate](#command-line-tool-and-cicd-gate)
10. [Connectors](#connectors)
11. [Measured results](#measured-results)
12. [Getting started](#getting-started)
13. [Configuration](#configuration)
14. [API reference](#api-reference)
15. [Project structure](#project-structure)
16. [Testing and benchmarks](#testing-and-benchmarks)
17. [Security and privacy notes](#security-and-privacy-notes)
18. [Team](#team)

---

## What FinAUDIT does

Banks and payment companies must prove that their payment, KYC (Know Your Customer) and risk datasets satisfy
privacy, card-security, anti-money-laundering and risk-data regulations at the same time. Manual review reads the very
records it is meant to protect, and AI-only tools can state a compliance verdict that nothing actually computed.

FinAUDIT takes a different approach:

1. **Profile, then discard.** A dataset is reduced in memory to a *metadata projection* — column statistics plus
   counts from value detectors. Raw rows are deleted at the end of the request and are never stored or sent anywhere.
2. **Code decides.** 66 deterministic rules across six standards compute every score and verdict.
   The same input always produces the same result.
3. **AI explains, cites and fixes.** A seven-node LangGraph pipeline turns the verdicts into a cited remediation plan,
   verifies its own narrative against the verdicts, and generates runnable fix code. It can never change a score.
4. **Everything is provable.** Every report is RSA-PSS signed, appended to a hash-chained ledger, and verifiable by
   anyone — in the browser, with no trust in the server.

---

## Key features

| Area | Feature |
| :--- | :--- |
| **Privacy** | Metadata-only processing · raw rows discarded per request · small-sample suppression of min/max/mean · optional *strict* privacy mode · sensitive column names pseudonymised before any AI call |
| **Profiling** | pandas engine for small files, **DuckDB streaming engine** for large ones (exact SQL aggregates + seeded reservoir sample, constant memory) · CSV, JSON, Excel, Parquet up to 50 MB in the UI, unlimited via CLI |
| **Detection** | In-boundary value detectors: Luhn card numbers, masked PANs, magnetic-stripe track data, LEI check digits, PII hidden in free text, date validity, Benford's-law deviation, live currency codes |
| **Scoring** | 66 rules · graded score (partial credit) and binary score · coverage disclosed · *not assessable* rules excluded (no unearned points) · severity levels · **blockers force an Adverse opinion** · 8 quality dimensions |
| **Standards** | General Transaction (data quality), GDPR, Visa CEDP, AML / FATF, PCI DSS, Basel II / III — or all six at once |
| **Agentic AI** | 7-node LangGraph pipeline · regulatory retrieval (BM25) with clause citations · Pydantic-validated structured output · narrative verifier · remediation code generator · deterministic fallback when no model key is set |
| **Remediation** | Executable **Fix kit**: DuckDB SQL fix script, Great Expectations suite, dbt `schema.yml` tests |
| **Human in the loop** | AI-suggested semantic column mappings that apply only after an analyst confirms them |
| **Governance** | Metadata-only audit history (SQLite) · schema-drift detection between audits · new-sensitive-column alerts · score trends · filterable History page |
| **Trust** | RSA-PSS (RSA-2048, SHA-256) signatures · canonical JSON fingerprints · hash-chained append-only ledger · signed-context enforcement on re-score and chat · public verification page with sample genuine/tampered reports · QR code on every PDF |
| **Reference data** | Apizie API: today's traded currencies and ECB / market FX rates (USD-normalised volume); GLEIF LEI and SEC company lookups when the plan allows |
| **Delivery** | React dashboard · signed JSON + PDF export · AI auditor chat · CLI (`finaudit`) · reusable GitHub Action · Docker, Render and Railway configs |

---

## Architecture

```mermaid
flowchart LR
    subgraph Sources
        U[Browser upload]
        C[CLI / GitHub Action]
        X[S3 · GCS · HTTPS · Postgres · MySQL · SQLite · Snowflake · BigQuery]
    end

    subgraph Boundary["Privacy boundary (single request, in memory)"]
        P[Profiler<br/>pandas ≤200k rows · DuckDB above]
        D[Value detectors<br/>Luhn · LEI · PII-in-text · Benford · dates · currencies]
    end

    U & C & X --> P --> D
    D -->|metadata projection only| R[Rules engine<br/>66 rules · coverage · severity · blockers]
    R --> S[Scoring<br/>graded · binary · dimensions · opinion]
    S --> A

    subgraph A[Agentic pipeline · LangGraph]
        direction TB
        A1[Privacy guardrail] --> A2[Metadata analyst] --> A3[Insights] --> A4[Regulatory retriever · BM25]
        A4 --> A5[Advisor · Gemini · structured output] --> A6[Narrative verifier] --> A7[Remediation code generator]
    end

    A --> T[Provenance<br/>RSA-PSS signature · hash-chained ledger]
    T --> H[(Metadata-only history<br/>SQLite)]
    T --> O[Dashboard · PDF + QR · signed JSON · Fix kit · CLI exit code]
```

**Four layers**

| Layer | Responsibility | Main code |
| :--- | :--- | :--- |
| 1 · Profiling | Stream the source, compute statistics and detector counts, discard rows | `services/ingestion.py`, `services/profiler_sql.py`, `services/connectors.py` |
| 2 · Rules | Map columns to concepts (by name, value or human mapping), run 66 rules, score | `core/vocab.py`, `core/rules_engine.py`, `services/scoring.py` |
| 3 · Agentic | Retrieve regulation, advise, verify, generate fixes | `ai/agent.py`, `ai/retrieval.py`, `ai/regulations.json`, `services/remediation.py` |
| 4 · Trust & delivery | Sign, chain, store history, detect drift, serve UI / CLI | `services/provenance.py`, `services/history.py`, `services/drift.py`, `finaudit_cli.py`, `frontend/` |

---

## The web app, screen by screen

A global sidebar links **New audit**, **Live run**, **History** and **Verify a report** on every page, with a dark-mode toggle.

### New audit
- Drag-and-drop upload (CSV, JSON, Excel, Parquet).
- Choose one standard or **All standards (compare all six)**.
- Privacy mode: *Standard* or *Strict*.
- Optional live reference data (Apizie).
- Two synthetic demo datasets (no real people):
  - **Dataset 1 — Clean payments**: masked cards, valid codes, recent dates → passes.
  - **Dataset 2 — Risky payments**: stored card numbers and CVV, ID numbers in notes, wrong dates, duplicates → fails.

### Live run (dashboard)
The header shows file, rows, columns, privacy mode, profiling engine and drift baseline, plus **Signed JSON** and **PDF report** downloads.
The other five standards are pre-computed in the background, so switching standard is instant (green dot = ready).

| Tab | What it shows |
| :--- | :--- |
| **Overview** | Blocker banner · score gauge with coverage ring · audit opinion (Unqualified / Qualified / Adverse) · binary score · rules passed / failed / not assessable · dimension radar · AI executive analysis with verification badge · cited remediation plan |
| **Standards matrix** | The same profile scored under all six standards, graded vs binary |
| **Rules** | Every rule with status, severity, dimension and evidence; filters and search |
| **Column intelligence** | Per-column concepts and evidence (name / value / mapped), detector rates, sensitive flags, **human-in-the-loop mapping**, live FX and LEI lookups |
| **Fix kit** | Downloadable DuckDB SQL, Great Expectations suite and dbt tests |
| **Drift & history** | Breaking / compatible schema changes, new sensitive columns, distribution shifts, score trend, choose any earlier audit as baseline |
| **Trust & verification** | Digital seal, fingerprint, in-browser and server verification, public key, ledger chain |

An **Ask the auditor** button opens an AI chat drawer that answers only from the signed audit record. The live run survives a browser refresh.

### History
Every audit the server has run — fingerprints, scores and statistics only.
Filters (file search, standard, opinion, period, blockers only), summary KPIs, score-over-time chart,
**Open** (shows the stored signed report instantly, with all six standards ready) and **Verify** per row.

### Verify a report
Drop a signed JSON or paste a fingerprint from the PDF QR code. The signature is checked in the browser (WebCrypto)
and by the server, and the ledger is searched. Built-in samples:
**Sample A — Genuine report** (every check valid) and **Sample B — Tampered report** (score edited after signing → NOT valid).

### Demo history
`backend/seed/demo_history.db` holds both demo datasets audited under all six standards (metadata only).
When a deployment starts with an empty History it imports these audits and **re-signs each record with its own key**,
so the hosted dashboard is populated after every restart and Open / Verify work without sharing a private key.
Set `FINAUDIT_SEED_DEMO=0` to start empty; rebuild with `python scripts/build_demo_seed.py`.

---

## Standards and rules

| Standard | Focus | Example rules |
| :--- | :--- | :--- |
| General Transaction | Data quality across 8 dimensions | completeness, uniqueness of IDs, valid dates, currency validity, freshness |
| GDPR | Privacy | purpose and consent basis, data minimisation, storage limitation, special-category data, PII in free text |
| Visa CEDP | Commercial payment data | no unauthorised PAN storage, required enhanced-data fields |
| AML / FATF | Anti-money laundering | KYC identifiers, record keeping, wire-transfer data, suspicious-pattern support |
| PCI DSS v4.0 | Card security | no CVV / track data retention (3.3.1), PAN unreadable (3.5.1) |
| Basel II / III (BCBS 239) | Risk data aggregation | amount accuracy (refund-aware), duplicate prevention, counterparty LEI, timeliness |

**How scoring works**

- **Graded score** — each rule earns partial credit (Σ weight × score / Σ weight).
- **Binary score** — pass/fail per rule, reported alongside for comparison.
- **Coverage** — share of rules that had evidence. Rules with no evidence are *not assessable* and leave the denominator, so no score is unearned.
- **Severity** — blocker, critical, major, minor.
- **Blockers** (e.g. stored CVV or raw PAN) force an **Adverse** opinion regardless of the score.
- **Opinion** — Unqualified (clean), Qualified (fair except for listed matters), Adverse (does not meet the standard).

Column concepts are matched token-by-token with per-concept exclusions (so `updated_by` is not a date and `national_id`
is not a country), confirmed by value detectors, or set by an analyst through human-in-the-loop mapping.

---

## Value detectors

Detectors run inside the privacy boundary and keep **only counts or rates**:

| Detector | What it finds |
| :--- | :--- |
| Luhn PAN | Real card numbers (check-digit valid), even in renamed columns |
| Masked PAN | Properly masked cards (e.g. `411111******1234`) |
| Track data | Magnetic-stripe data that must never be stored |
| LEI | Legal Entity Identifiers validated with ISO 17442 / ISO 7064 check digits |
| PII in text | National ID numbers, IBANs (mod-97), e-mails and card numbers hidden in notes |
| Dates | Date-like text that fails to parse or swaps day and month |
| Benford | First-digit mean absolute deviation on amounts (possible manipulation) |
| Currency | ISO 4217 codes, optionally checked against today's traded currencies (Apizie) |
| Refunds | Negative amounts explained by refund / credit transaction types |

---

## Agentic AI pipeline

Seven LangGraph nodes, each receiving only metadata and verdicts:

1. **Privacy guardrail** — pseudonymises sensitive column names before any model call.
2. **Metadata analyst** — classifies the dataset (e.g. cardholder data, ledger, KYC).
3. **Insights** — summarises scores, failures and largest score losses.
4. **Regulatory retriever** — BM25 search over a curated clause corpus (`ai/regulations.json`).
5. **Advisor** — reasoning model (`gemini-3.1-pro-preview` by default) returns a Pydantic-validated plan where every step cites a clause.
6. **Narrative verifier** — drops steps that cite passing rules or unknown clauses, adds missing critical findings, flags unsupported numbers.
7. **Remediation code generator** — produces the SQL, Great Expectations and dbt artifacts.

The chat assistant and schema-mapping suggestions use a fast model (`gemini-3-flash-preview` by default).
Without a model key every feature still works: the plan, narrative and chat fall back to deterministic output.

---

## Trust: signatures, ledger and verification

- The **attested record** binds every number a report shows: scores, coverage, hashes of the metadata, rule results,
  analysis, mappings, drift baseline, fix artifacts and reference context.
- Its **fingerprint** is the SHA-256 of canonical JSON (sorted keys, normalised numbers), reproducible in any language.
- The fingerprint and timestamp are signed with **RSA-PSS** (RSA-2048, SHA-256, salt length 222).
- Each signature is appended to a **hash-chained ledger**; editing or removing an entry breaks the chain.
- **Signed context:** re-score, chat and mapping endpoints refuse metadata or scores that do not match a valid signature.
- **Verification:** `/api/verify`, the public key at `/api/public-key`, the browser verifier (WebCrypto), the Verify page, the PDF QR code and `finaudit verify`.

---

## Command-line tool and CI/CD gate

```bash
pip install ./backend

# score a file under PCI DSS; exit code 1 if below 85 or any blocker is found
finaudit audit payments.parquet --standard pci --fail-under 85

# all standards, write signed JSON and the fix kit
finaudit audit payments.parquet --standard all --json report.json --sign \
  --sql-fix fix.sql --expectations ge.json --dbt schema.yml

# object storage with aggregates only (no value sample leaves the source)
finaudit audit "s3://bucket/exports/*.parquet" --standard pci --strict-pushdown

# a database table
finaudit audit postgresql://user@host/db --table public.payments --standard basel

finaudit verify report.json      # verify a signed report
finaudit rules --standard gdpr   # list the rule catalogue
```

Other options: `--privacy strict`, `--reference` (Apizie), `--explain` (AI narrative), `--allow-blockers`, `--table-name`, `-v`, `-q`.

**GitHub Action**

```yaml
- uses: Anish-Ramesh/FinAUDIT---VISA-AI-HACKATHON@main
  with:
    source: exports/payments.parquet
    standard: pci,gdpr
    fail-under: "85"
```

The action uploads the JSON report, SQL fix, expectations and dbt tests as build artifacts.

---

## Connectors

| Source | How |
| :--- | :--- |
| Local files and globs | CSV, JSON, Excel, Parquet |
| `s3://`, `gs://`, `https://` | DuckDB `httpfs` |
| PostgreSQL, MySQL, SQLite | DuckDB attach |
| Snowflake, BigQuery and other SQLAlchemy URLs | Aggregate push-down; `--strict-pushdown` keeps value samples at the source |

---

## Measured results

From `backend/benchmarks` (results in `benchmarks/results/`), comparing the baseline rule engine
(`benchmarks/legacy_v1`) with the current engine on identical synthetic data:

| Measure | Baseline | FinAUDIT |
| :--- | :--- | :--- |
| Rules that can never fail (30,000 fuzzed profiles) | 16 | **0** |
| Ordinary column names misread as sensitive concepts | 11 / 16 | **0 / 16** |
| Planted defects detected | 2 / 9 | **9 / 9** |
| PCI DSS score of a dataset with renamed card columns | 100 | **63.0** |
| 1,000,000 rows profiled | 54.3 s | **20.2 s** (DuckDB) |
| pandas vs DuckDB verdict differences | — | **0** |
| Distinct reports for repeated identical runs | — | **1** (deterministic) |

---

## Getting started

### Option 1 — Docker

```bash
git clone https://github.com/Anish-Ramesh/FinAUDIT---VISA-AI-HACKATHON.git
cd FinAUDIT---VISA-AI-HACKATHON
docker build -t finaudit .
docker run -p 8080:8080 --env-file backend/.env finaudit
# open http://localhost:8080
```

### Option 2 — Local development

```bash
# backend
cd backend
python -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt
uvicorn main:app --reload --port 8000

# frontend (separate terminal)
cd frontend
npm install
npm run dev                        # or: npm run build, then copy dist/ to backend/static/
```

The backend also serves the built frontend from `backend/static/`, so `http://localhost:8000` works on its own.

### Deploy

`render.yaml` (Render, Docker runtime) and `railway.json` (Railway) are included. Set the secrets listed below in the host's environment settings.

---

## Configuration

All keys are optional. Without them, scoring, signatures, PDF and history all work; AI text falls back to deterministic output.

```ini
# AI models (Google Gemini)
GOOGLE_API_KEY=...                       # advisory pipeline
GOOGLE_CHAT_API_KEY=...                  # chat (falls back to GOOGLE_API_KEY)
FINAUDIT_REASONING_MODEL=gemini-3.1-pro-preview
FINAUDIT_FAST_MODEL=gemini-3-flash-preview

# Signing — set this in production so signatures stay valid across restarts
FINAUDIT_PRIVATE_KEY=...                 # PEM or base64-encoded PEM

# Live reference data
APIZIE_API_KEY=...

# Limits and behaviour
FINAUDIT_MAX_UPLOAD_MB=50
FINAUDIT_PROFILER=auto                   # auto | pandas | duckdb
FINAUDIT_SMALL_N=10                      # suppress extrema below this row count
FINAUDIT_DETECTOR_SAMPLE=200000          # max values read per column by detectors
FINAUDIT_REQUIRE_SIGNED_CONTEXT=1        # refuse unsigned context on re-score/chat
FINAUDIT_SEED_DEMO=1                     # load demo audits into an empty History
FINAUDIT_CORS_ORIGINS=*
FINAUDIT_HISTORY_DB=...                  # default backend/data/finaudit.db
FINAUDIT_LEDGER_PATH=...                 # default backend/data/ledger.jsonl
```

---

## API reference

All endpoints are under `/api`.

| Method | Path | Purpose |
| :--- | :--- | :--- |
| GET | `/health` | Status, model availability, key id, standards |
| POST | `/analyze` | Upload and audit a file |
| POST | `/analyze/re-evaluate` | Re-score a signed profile under another standard / mapping / baseline |
| POST | `/analyze/matrix` | Score a profile under all standards |
| POST | `/mapping/suggest` | Human-in-the-loop column mapping suggestions |
| POST | `/drift` | Compare two profiles |
| GET | `/history`, `/history/runs` | History by dataset; filtered audit list with summary |
| GET | `/history/run/{id}` | Stored signed report plus the same profile's other standards |
| GET | `/rules`, `/regulations` | Rule catalogue; regulatory clause search |
| POST | `/chat` | AI auditor chat (signed context only) |
| GET | `/public-key` | Published verification key |
| POST | `/verify` | Verify a provenance block and report body |
| GET | `/ledger`, `/ledger/{fingerprint}` | Ledger entries and integrity; lookup by fingerprint |
| GET | `/verify/sample` | Genuine and tampered sample reports for the Verify page |
| GET | `/reference/status`, `/reference/fx`, `/reference/company`, `/reference/lei` | Live reference data (Apizie) |
| GET | `/sample-dataset?kind=governed\|risky` | Synthetic demo datasets |

Interactive docs are available at `/docs` when the server is running.

---

## Project structure

```
├── backend/
│   ├── main.py                 FastAPI app, static frontend, demo-history loader
│   ├── finaudit_cli.py         `finaudit` command-line tool
│   ├── api/endpoints.py        REST API
│   ├── core/                   concept vocabulary and 66-rule engine
│   ├── services/               ingestion, DuckDB profiler, connectors, scoring, provenance,
│   │                           history, drift, remediation (fix kit), reference data (Apizie)
│   ├── ai/                     LangGraph pipeline, BM25 retrieval, regulation corpus
│   ├── benchmarks/             synthetic corpus, fuzzing, baseline engine, results
│   ├── seed/demo_history.db    demo audits loaded into an empty History
│   ├── scripts/                build_demo_seed.py
│   ├── tests/                  pytest suite
│   └── static/                 built frontend served by the backend
├── frontend/src/
│   ├── App.jsx                 routing, live-run cache, background pre-computation
│   ├── components/             layout + sidebar, upload, chat drawer, gauge, dashboard tabs
│   ├── pages/                  Dashboard (live run), History, Verify
│   └── lib/                    API client, in-browser verification, formatting
├── action.yml                  reusable GitHub Action (compliance gate)
├── .github/workflows/ci.yml    tests on every push
├── Dockerfile · render.yaml · railway.json
└── README.md
```

---

## Testing and benchmarks

```bash
cd backend
python -m pytest tests -q                   # 67 tests
python -m benchmarks.run_benchmark          # full benchmark → benchmarks/results/
python -m benchmarks.run_benchmark --quick  # ~1 minute
```

Tests cover rule verdicts, detectors, scoring, pandas/DuckDB parity, connectors, signing and tamper detection,
signed-context enforcement, history filters, stored-report reopening, demo-history import with a different key,
and the Verify-page samples.

---

## Security and privacy notes

- Raw records never leave the request; only statistics, detector counts and hashes are stored.
- No secrets are committed: keys come from environment variables or a local, git-ignored key file.
- Uploads are size-limited, and static file serving is protected against path traversal.
- Sensitive column names are pseudonymised before any model call; the AI never sees values.
- Demo datasets are fully synthetic and contain no real people.

---

## Team

**Ganesh Arihanth B** · **Anish R** — B.E. CSE (Artificial Intelligence and Machine Learning), Chennai Institute of Technology
Supervisor: Dr. N. Kandhavel · Head of Department: Dr. R. Gowri

Built for the Visa AI Hackathon.

**FinAUDIT — trust your data, prove your compliance.**
