# GeneDoc

An agent that helps a medical geneticist (Facharzt für Humangenetik) analyse rare-disease cases and draft
the German genetic report. Research prototype: public and synthetic data only, not for patient care.

- **Backend:** FastAPI + [Pydantic AI](https://ai.pydantic.dev) agent (Claude Opus 5.5) with genetics tools
  (local HPO, Ensembl VEP, gnomAD, ClinVar, PubMed, deterministic ACMG), SQLite.
- **Frontend:** React + Vite + [CopilotKit](https://copilotkit.ai), talking to the agent over
  [AG-UI](https://docs.ag-ui.com): streamed reasoning, tool calls as cards, live shared state, human in the loop.

Architecture, MVP scope and milestones: [docs/ARCHITECTURE_AND_MVP.md](docs/ARCHITECTURE_AND_MVP.md).
Step-by-step guide to run and test it yourself: [docs/RUNNING.md](docs/RUNNING.md).

## Quick start

```bash
# 1. Reference data (HPO ontology, annotations, German labels; ~80 MB) into data/reference
scripts/fetch_reference_data.sh

# 2. Settings
cp .env.example .env        # add ANTHROPIC_API_KEY or OPENROUTER_API_KEY, or set GENEDOC_MODEL=test to try the UI offline

# 3a. Docker
docker compose up --build   # UI on http://localhost:5173, API on http://localhost:8000/docs

# 3b. Or run directly
cd backend && uv sync   # also installs the dev group (pytest, respx)
set -a; source ../.env; set +a
GENEDOC_DATA_DIR=../data .venv/bin/uvicorn genedoc.main:app --reload --port 8000
cd frontend && npm install && npm run dev
```

Sixteen cases are created on first start: a synthetic cystic fibrosis demo and 15 public Phenopacket Store
cases (the test corpus, see `docs/ARCHITECTURE_AND_MVP.md`), each with a German referral letter and 90 decoy variants. Use the step buttons
*1 · Phänotyp erfassen*, *2 · Varianten analysieren*, *3 · Befund entwerfen*, or chat with the agent.
Import cases from [Phenopacket Store](https://github.com/monarch-initiative/phenopacket-store) with the
*Phenopacket* button: the causal variant is kept as ground truth and spiked into a background VCF.

## Headless runs

```bash
cd backend
python -m genedoc.cli list              # case ids
python -m genedoc.cli run CASE_ID       # phenotype -> analyse -> report, then score against ground truth
```

The 15 bundled public cases are the test corpus; `list` shows each case's difficulty and whether it is held out
(published in 2026). The Kabuki case (KMT2D, `PMID_25142838_P2`) is the MVP reference case.

To compare models, set `OPENROUTER_API_KEY` and pick one per run; the usage summary includes OpenRouter's billed cost:

```bash
GENEDOC_MODEL=openrouter:anthropic/claude-opus-5.5 python -m genedoc.cli run CASE_ID
GENEDOC_MODEL=openrouter:google/gemini-3.8-flash   python -m genedoc.cli run CASE_ID
```

The model needs tool calling; OpenRouter only routes to endpoints that support it.

## Tests

```bash
cd backend && uv run pytest
```

Includes an end-to-end AG-UI run against the scripted offline model (`GENEDOC_MODEL=test`).

## Layout

```
backend/genedoc/
  main.py            FastAPI: REST + AG-UI endpoint
  agent/             Pydantic AI agent, tools, shared state, prompts, offline test model
  services/          HPO, VEP, gnomAD, ClinVar/PubMed, ACMG, VCF, phenopackets, HTTP cache
  cases.py, db.py    SQLite access
backend/demo/        synthetic demo case and background VCF
frontend/src/
  components/        workspace, panels, CopilotKit tool renderers and HITL
  lib/               API client, case hook, step prompts
docs/                architecture and MVP plan
scripts/             reference data download
```
