# Running GeneDoc yourself

Research prototype: public or synthetic data only.

## 1. One-time setup

```bash
scripts/fetch_reference_data.sh      # HPO ontology, annotations, German labels (~80 MB) into data/reference
cp .env.example .env                 # only if .env does not exist yet
```

In `.env`, set at least these two lines:

```bash
OPENROUTER_API_KEY=sk-or-...                        # https://openrouter.ai/keys
GENEDOC_MODEL=openrouter:anthropic/claude-haiku-5.5   # cheap for testing; note the dot in "5.5"
```

Other models: `openrouter:anthropic/claude-sonnet-5.5`, `openrouter:anthropic/claude-opus-5.5`,
`openrouter:google/gemini-3.8-flash`, `openrouter:openai/gpt-5.5`. `GENEDOC_MODEL=test` runs a scripted offline
model without any key, which is enough for clicking through the UI.

## 2. Start without Docker

Two terminals, from the repo root.

```bash
# Terminal 1: backend on http://localhost:8000 (API docs at /docs, health at /api/health)
cd backend
uv sync
set -a; source ../.env; set +a
GENEDOC_DATA_DIR=../data uv run uvicorn genedoc.main:app --reload --port 8000
```

```bash
# Terminal 2: frontend on http://localhost:5173 (proxies /api to the backend)
cd frontend
npm install
npm run dev
```

Check that `curl localhost:8000/api/health` shows your model and `hpo_terms_loaded` above 0.

## 2b. Or with Docker

```bash
docker compose up --build    # same ports; reads .env; data stays in ./data
```

## 3. Click through the Kabuki case

1. Open http://localhost:5173. Two cases are seeded on first start. Pick **Öffentlicher Fall: 5-jähriges Mädchen
   mit Entwicklungsverzögerung und Kleinwuchs (Phenopacket Store)**. The other one is the synthetic
   cystic fibrosis demo.
2. **1 · Phänotyp erfassen**: the agent reads the German letter and proposes HPO terms, each with a quote from the
   letter as evidence, including negated findings. A card **Bitte HPO-Terme bestätigen** appears in the chat, with
   present and negated findings in separate groups. Untick anything wrong (**Alle** / **Keine** help), then press
   **… übernehmen**. The status line above the chat says when the agent is waiting for you, and the step buttons
   stay disabled until you confirm.
3. **2 · Varianten analysieren**: annotation (VEP, gnomAD), filtering, phenotype-based gene ranking, ClinVar and
   PubMed checks. The status line shows the step and the tool being called. Candidates appear under **Kandidaten**:
   each evidence code with strength, points and the agent's reasoning, the point total and the class computed from
   it, plus links to OMIM, ClinVar and gnomAD. Press **Akzeptieren** or **Verwerfen**. The **Varianten** tab sorts
   by phenotype match, AF, effect or gene (click a column header; click again to reverse) and filters by a gene list,
   consequence, minimum effect and maximum AF.
4. **3 · Befund entwerfen**: the German report draft (Indikation, Klinik, Methode, Befund, Beurteilung,
   Empfehlung), with PMIDs linked to PubMed. It takes your candidate decisions into account. Edit a section with
   **Bearbeiten** (or a double click) and **Speichern**; edited sections are marked, and **↺ Agent-Entwurf** brings
   back the agent's text. **Export (Markdown)** downloads it.

You can also ask questions in the chat box at any point, for example „Warum nicht WDR26?“.

With Haiku 5.5 a full run takes about 2 minutes and costs about 3 cents. The expected answer is KMT2D
c.3754C>T p.(Arg1252Ter), heterozygous, Kabuki syndrome 1, Pathogenic.

**Start over:** stop the backend and delete `data/genedoc.sqlite` and `data/uploads/`. The cases are re-seeded on
the next start. Keep `data/cache/`: it holds cached API responses and makes reruns faster.

## 4. Headless run and score (CLI)

```bash
cd backend
set -a; source ../.env; set +a
GENEDOC_DATA_DIR=../data uv run python -m genedoc.cli list          # case ids
GENEDOC_DATA_DIR=../data uv run python -m genedoc.cli run CASE_ID   # phenotype -> analyse -> report, then score
```

Pick another model for a single run with
`GENEDOC_MODEL=openrouter:google/gemini-3.8-flash uv run python -m genedoc.cli run CASE_ID`.
In the CLI the doctor is simulated, so every proposed HPO term is confirmed. Run on a fresh case: the score
counts everything stored on the case, including earlier runs. `cli score CASE_ID` re-prints the score.

## Tests

```bash
cd backend && uv run pytest -q      # offline: scripted model, mocked APIs
```
