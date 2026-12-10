# ClinicMind — LLM Memory Layer and Agent Tools for a Clinic CRM

ClinicMind is a clinic-enquiry CRM backend with an AI memory layer, retrieval pipeline, integrations, and tools that can be used by an AI agent.

It is designed to address a common problem in clinic communication: useful context gets scattered across conversations. For example, a patient may mention a treatment preference, change their budget, or update their availability. ClinicMind stores relevant facts, tracks changes, and retrieves useful context when an assistant needs to respond.

**Project scope:** This is an educational software prototype using synthetic demonstration data. It is not a medical device or a system for making clinical decisions.

## Key features

| Component | Implementation |
|---|---|
| CRM backend | FastAPI endpoints for leads, conversations and messages |
| Database | PostgreSQL, SQLAlchemy and Alembic migrations |
| Memory extraction | Gemini-powered fact extraction with Pydantic schema validation |
| Memory reconciliation | ADD, SUPERSEDE and NOOP decisions, with historical records |
| Retrieval | Hybrid retrieval using semantic similarity, keyword matching, recency and importance |
| Embeddings | PostgreSQL with pgvector |
| Context construction | Token-budgeted context supplied to the assistant |
| Background processing | PostgreSQL-backed job queue, worker, retries, backoff and stale-job recovery |
| Integrations | Gmail OAuth sync, Slack alerts, Google Docs and webhook integrations |
| Webhook security | HMAC-SHA256 verification, replay protection and database-backed idempotency |
| Agent tools | Function-calling assistant and Model Context Protocol (MCP) server |
| Evaluation | Synthetic scenarios comparing full-history, summary and memory-based approaches |
| Tests | Automated pytest suite |

## Memory pipeline

```text
Conversation
     |
     v
LLM fact extraction
     |
     v
Pydantic schema validation
     |
     v
Memory reconciliation
  /       |        \
 ADD   SUPERSEDE   NOOP
  \       |        /
     v
PostgreSQL + pgvector
     |
     v
Hybrid retrieval
     |
     v
Token-budgeted context
     |
     v
Assistant response
```

The reconciliation stage is important because memories can change. A newer fact can supersede an older one without losing the historical record.

## Agent and MCP integration

ClinicMind exposes a shared tool layer to both its built-in function-calling assistant and an MCP server.

This separates the business operations from the model interface. An agent can call supported tools rather than directly manipulating the database.

External actions that require approval should remain subject to human confirmation.

## Evaluation

The evaluation framework uses synthetic patient scenarios and questions to compare:

- Full conversation history
- Summary-based context
- Memory-based retrieval

It measures answer accuracy, stale-answer behavior, prompt-token usage and latency. The latest local evaluation dataset contains **12 scenarios and 72 questions**.

Run the evaluation using:

```powershell
python -m evals.run --leads 2 --strategies memory --sleep 2
```
The committed sample report was generated using `--leads 2`, so it
covers 2 scenarios and 12 questions. It is a quick demonstration run,
not a full 72-question evaluation. The complete fixture dataset contains
12 scenarios and 72 questions.

The evaluation command above runs the memory strategy for a small number of leads; use the evaluation runner's supported options when comparing strategies.

Evaluation results depend on the dataset, model, configuration and environment. They should not be interpreted as clinical performance.

## Tech stack

- Python
- FastAPI
- PostgreSQL
- SQLAlchemy and Alembic
- pgvector
- Gemini API
- Pydantic
- MCP
- Docker Compose
- pytest

## Setup — Windows PowerShell

### 1. Clone the repository

```powershell
git clone https://github.com/Manha27/clinicmind.git
cd clinicmind
```

### 2. Create and activate a virtual environment

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
```

### 3. Install dependencies

```powershell
pip install -r requirements.txt
```

### 4. Configure environment variables

```powershell
copy .env.example .env
```

Add the required configuration to `.env`, including the Gemini API key and webhook secret. Configure integration credentials only if you intend to test those integrations.

Never commit `.env` or API credentials.

### 5. Start the database

```powershell
docker compose up -d
```

### 6. Apply database migrations

```powershell
alembic upgrade head
```

### 7. Seed demonstration data

```powershell
python -m app.seed
python -m scripts.seed_demo
```

Use only synthetic demonstration data.

### 8. Start the API

```powershell
uvicorn app.main:app --reload
```

Open:

- Application UI: `http://127.0.0.1:8000/ui/`
- API documentation: `http://127.0.0.1:8000/docs`

### 9. Start the background worker

In a second terminal, activate the virtual environment and run:

```powershell
python -m app.worker
```

The worker processes queued jobs, including message-to-memory processing.

## Setup — Linux (Ubuntu)

The following instructions use Ubuntu with Python 3.10+ (Python 3.12 is recommended), Docker Engine and the Docker Compose plugin.

### 1. Install system prerequisites

```bash
sudo apt update
sudo apt install -y git python3 python3-venv python3-pip
```

Install Docker Engine and the Docker Compose plugin using the [official Docker instructions](https://docs.docker.com/engine/install/ubuntu/). Confirm that both are available:

```bash
docker --version
docker compose version
```

If your user does not have permission to run Docker, follow Docker's post-installation steps or prefix Docker commands with `sudo`.

### 2. Clone the repository

```bash
git clone https://github.com/Manha27/clinicmind.git
cd clinicmind
```

### 3. Create and activate a virtual environment

```bash
python3 -m venv .venv
source .venv/bin/activate
```

Upgrade pip and install the project dependencies:

```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### 4. Configure environment variables

```bash
cp .env.example .env
nano .env
```

Set at least a valid `GEMINI_API_KEY` and a non-placeholder `WEBHOOK_SECRET`. The example `DATABASE_URL` matches the database service in the supplied Docker Compose file. Configure optional integration credentials only when using those integrations.

Keep `.env` private; never commit API keys or secrets.

### 5. Start PostgreSQL with pgvector

```bash
docker compose up -d
docker compose ps
```

### 6. Apply migrations and seed synthetic demo data

```bash
alembic upgrade head
python -m app.seed
python -m scripts.seed_demo
```

Use only synthetic demonstration data.

### 7. Start the API

```bash
uvicorn app.main:app --reload
```

Open the UI at `http://127.0.0.1:8000/ui/` or the API documentation at `http://127.0.0.1:8000/docs`.

### 8. Start the background worker

Open a second terminal, navigate to the project directory, and activate the environment:

```bash
cd clinicmind
source .venv/bin/activate
python -m app.worker
```

### 9. Run tests

With the database container running, create the test database if it does not already exist:

```bash
docker exec -it clinicmind-db psql -U clinicmind -d clinicmind -c "CREATE DATABASE clinicmind_test;"
python -m pytest -q
```

The automated tests use mocked model and integration responses where appropriate, so routine test execution does not require live third-party services.

## Tests

Create the test database if it does not already exist:

```powershell
docker exec -it clinicmind-db psql -U clinicmind -d clinicmind -c "CREATE DATABASE clinicmind_test;"
```

Run:

```powershell
python -m pytest -q
```

The automated tests use mocked model and integration responses where appropriate, avoiding dependence on live third-party services for routine test execution.

## Repository structure

```text
app/            API, memory pipeline, jobs, integrations, tools and UI
mcp_server/     MCP server
evals/          Synthetic evaluation scenarios, scoring and runner
scripts/        Demo seeding and utility scripts
migrations/     Alembic database migrations
tests/          Automated tests
docs/           Architecture and setup documentation
```

## Limitations

- The project uses synthetic demonstration data.
- LLM extraction and generated answers can be incorrect.
- Retrieval quality depends on the quality of extracted facts and available conversation context.
- External integrations require their own credentials and configuration.
- The prototype is not validated for clinical use or regulated medical workflows.

## Future improvements

- Broader evaluation across more varied conversation scenarios.
- Better retrieval and memory-conflict evaluation.
- More robust observability for background jobs and integrations.
- Improved permission controls and auditability.
- Additional failure and recovery tests.

## Demo

A useful demonstration sequence is:

1. Open a synthetic lead and inspect its conversation.
2. Add a new fact and show how it is extracted into memory.
3. Change a fact and demonstrate the superseding behavior.
4. Ask the assistant a question that requires retrieving stored context.
5. Inspect the context supplied to the assistant.
6. Show the MCP tools and evaluation interface.

For architecture and integration details, see:

- `docs/architecture.md`
- `docs/SETUP.md`
