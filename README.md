# ClinicMind

**Clinic CRM with persistent AI memory and context-aware assistance**

[Live ClinicMind demo](https://clinicmind-ten.vercel.app) · [Architecture](docs/architecture.md) · [Recorded memory evaluation](evals/output/report.md)

ClinicMind is a clinic-enquiry CRM prototype that helps staff retain useful context across patient conversations. It extracts structured facts from messages, reconciles changes instead of silently overwriting history, retrieves relevant active memories, and supports questions grounded in recorded information.

The live demo uses a **staff-authenticated, clinic-scoped workspace** with synthetic patient scenarios. ClinicMind is an engineering demonstration, **not a medical device or a production patient-record system**. Do not add identifiable patient information to the public demo.

## Live demo

**https://clinicmind-ten.vercel.app**

The hosted Vercel application requires a staff login. Credentials are **not public**; a recruiter needs an authorized demo account rather than your personal password. New staff accounts are provisioned with the local `scripts.add_staff` command against the connected database (see [hosted setup](CLINIC.md)).

When an authenticated clinic workspace has no patients, the application attempts to add three fictional patients and their conversation histories. It then attempts fact extraction; extracted memories require working Gemini configuration, and any unsuccessful extraction can be retried from the conversation. Seeding is not a guarantee that every memory will already exist.

### What staff can do in the hosted workspace

| Section | Available workflow |
| --- | --- |
| Overview | Search the patient directory, select a record, create a patient record with recorded consent |
| Conversations | Read saved patient, clinic, and internal messages; add messages; manually trigger fact extraction |
| Patients | Browse and open clinic-scoped records |
| Patient memory | Inspect active, superseded, and rejected memories; reject incorrect facts |
| Memory activity | Inspect recorded reconciliation events (ADD / SUPERSEDE / NOOP) for a selected patient |
| Follow-ups | Create and complete patient-specific tasks, including tasks based on extracted commitments |
| Integrations | View recorded Google connection status and links to documented integration capabilities |
| AI assistant | Ask questions about the selected patient using retrieved memories; unknown details should be acknowledged rather than invented |

The hosted UI deliberately **does not include a separate Evaluation tab, a Load Demo Patients button, dashboard statistic cards, or a retrieved-context list under assistant answers**. Evaluation remains available through the repository. Integrations shown as code capabilities must not be confused with live connected accounts.

### Suggested demonstration

1. Sign in with an authorized demo staff account and select a **synthetic** patient, for example Priya Sharma.
2. Read an existing conversation and review the current extracted memories.
3. Add a message changing a preference or budget, then use **Extract facts from this conversation**.
4. Inspect the active and superseded memories and the reconciliation activity.
5. Ask the AI assistant for the current preference, and then ask for a fact missing from the record to test abstention.
6. Create a follow-up task and mark it complete.

An actual SUPERSEDE event depends on the extraction/reconciliation outcome. The CLI's `--stepwise` synthetic replay can demonstrate the history of changed facts more deterministically than seeding an entire conversation at once.

## How memory works

```text
Messages from patient / clinic / staff
                  |
          Gemini fact extraction
          + Pydantic validation
                  |
          Memory reconciliation
           ADD / SUPERSEDE / NOOP
                  |
        PostgreSQL + pgvector
                  |
          Hybrid memory retrieval
                  |
         Context-aware assistance
```

- **Structured extraction:** Selects explicitly supported facts, preferences and commitments from conversation text.
- **Reconciliation:** Preserves history when a fact is replaced; inactive and rejected memories are excluded from normal retrieval.
- **Retrieval:** Combines vector similarity, keyword matching, recency and importance to surface active context.
- **Agent tools and MCP:** A separate, more extensive FastAPI backend includes function-calling operations, a shared tool layer and an MCP server. Those tools are **not all interactive features of the hosted Vercel page**.
- **Integrations and background work:** The local backend contains Gmail/Google Docs OAuth, Slack, WhatsApp and webhook adapters, plus a PostgreSQL-backed job worker. These require separate credentials and services; they are not automatically connected in the public demo.

## Two application entry points

This repository intentionally retains **two different API/UI entry points**, which should not be confused.

| | Hosted recruiter demo | Local development / extended integrations |
| --- | --- | --- |
| Entry point | `api/index.py` | `app/main.py` |
| Frontend | `web/index.html` | `app/static/index.html` |
| Typical URL | [clinicmind-ten.vercel.app](https://clinicmind-ten.vercel.app) | `http://127.0.0.1:8000/ui/` |
| Authentication | Signed, HTTP-only staff session cookie | Separate local development API; not equivalent to hosted staff authentication |
| Features | Patient workspace, conversation notes, memory review, tasks, grounded questions | Extended API routers, integrations, jobs, MCP, evaluation-related endpoints |

**For recruiters, share the Vercel URL.** The older local interface and its tested routers remain because they underpin separate development and integration workflows; do not treat their features as deployed in the Vercel frontend.

## Tech stack

Python, FastAPI, PostgreSQL, SQLAlchemy, Alembic, pgvector, Pydantic, Gemini, HTML/CSS/JavaScript, Model Context Protocol (MCP), Docker Compose and pytest.

## Getting started locally

Requires Python 3.12 (recommended), PostgreSQL with pgvector (the included Docker Compose file can start this), and relevant environment variables.

```powershell
git clone https://github.com/Manha27/clinicmind.git
cd clinicmind
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
docker compose up -d
alembic upgrade head
python -m app.seed
python -m scripts.seed_demo
python -m uvicorn app.main:app --reload
```

Edit `.env` before starting migrations and the API. At minimum supply `DATABASE_URL`, a real `GEMINI_API_KEY` for extraction/answers, and appropriately random webhook/integration secrets where those features are enabled. The example values are placeholders, **not secure production settings**.

Open `http://127.0.0.1:8000/ui/` for the **local** application or `http://127.0.0.1:8000/docs` for its API explorer. The local demo-seeding script queues extraction; start the worker in a second terminal:

```powershell
python -m app.worker
```

For memory updates that explicitly replay a fictional patient's changed preference over time, use `python -m scripts.seed_demo --stepwise` in an appropriate test workspace. Avoid `--reset` on any database with data you need to keep.

### Hosted staff setup

The hosted Vercel application needs a PostgreSQL/pgvector database with migrations, `SESSION_SECRET`, `DATABASE_URL` and the appropriate model configuration. Provision staff with:

```powershell
python -m scripts.add_staff demo@example.com "Demo Clinic"
```

This script securely prompts for a password. Do not share your own credentials in GitHub, screenshots, application source or public recruiter materials. See [CLINIC.md](CLINIC.md) for deployment and privacy prerequisites.

### Optional integrations

See [docs/SETUP.md](docs/SETUP.md) for local Gmail/Google Docs, Slack, WhatsApp webhook, background worker and MCP configuration. These are separate capabilities that require credentials and explicit setup; the hosted Integrations page does not authenticate every provider.

## Tests and evaluation

With the test PostgreSQL database available:

```powershell
python -m pytest -q
```

GitHub Actions runs the test suite against PostgreSQL with pgvector. Routine tests mock external model and integration calls where needed.

The evaluation harness provides **12 synthetic scenarios / 72 questions** across full-history, summary and memory retrieval strategies. The checked-in sample report covers **only 2 scenarios / 12 questions for the memory strategy**:

| Recorded metric | Value |
| --- | --- |
| Answer accuracy | 12/12 (100%) |
| Stale-answer rate | 0% |
| Average prompt tokens | 448 |
| Median end-to-end latency | 5,382 ms |

These numbers come from [the recorded report](evals/output/report.md). They are **small-scale synthetic results, not live dashboard analytics or proof of production accuracy**, and the report does not provide a completed comparison with the other strategies.

A small evaluation run:

```powershell
python -m evals.run --leads 2 --strategies memory --sleep 2
```

Other evaluation strategies and full scenarios are implemented in `evals/`, but require appropriate runtime configuration and API access.

## Repository guide

```text
api/index.py, web/index.html   Vercel-hosted staff workspace
app/main.py, app/static/       Local extended API and development UI
app/memory/                    Extraction, reconciliation, retrieval, context
app/routers/, app/jobs/        Extended API routes and background work
app/integrations/              Gmail, Google Docs, Slack, OAuth and HTTP helpers
app/tools.py, app/agent.py     Shared agent tools and function calling
mcp_server/                    MCP tool server
migrations/                    Alembic database schema migrations
evals/                         Synthetic questions, scoring, recorded results
scripts/                       Staff provisioning, synthetic seeding, utilities
tests/                         API and memory tests
docs/                          Architecture and optional integration setup
```

## Scope and limitations

ClinicMind has not been validated for real clinical operations, diagnosis or treatment decisions. Model extraction and answers can be wrong or unavailable; the assistant's abstention behavior is a design goal rather than a guarantee. Some integrations require separate configuration, tokens and a running background worker. Production use would require additional access controls, auditing, security review, backups, healthcare/privacy compliance assessment and formal evaluation on appropriately governed data.

For the architecture and engineering tradeoffs, see [docs/architecture.md](docs/architecture.md).
