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

## 5. Compare models on the whole corpus (evaluation)

One command runs every corpus case on each model, scores it and writes a comparison table:

```bash
cd backend
set -a; source ../.env; set +a
GENEDOC_DATA_DIR=../data uv run python -m genedoc.cli eval --out ../data/eval/m3-first \
  --models openrouter:anthropic/claude-haiku-5.5 openrouter:anthropic/claude-sonnet-5.5 \
           openrouter:google/gemini-3.8-flash baseline:phenotype
```

- **Output:** `data/eval/m3-first/report.md` (the table), `results.jsonl` (one line per run with every metric,
  tokens, cost, time, tool retries, errors, git commit and prompt version) and `manifest.json`.
- **Resume:** run the same command again with the same `--out`. Finished runs are skipped, so an interrupted
  batch (Ctrl-C, laptop asleep, API outage) continues where it stopped. Add `--retry-errors` to rerun failed ones.
  Rate limits and API outages are retried once on their own (`--attempts`).
- **Subsets:** `--cases PMID_25142838_P2 PMID_28841907_boy`, `--held-out` (only the five 2026 cases) or
  `--no-held-out`. Start with one case to check the setup: `--cases PMID_25142838_P2 --models openrouter:anthropic/claude-haiku-5.5`.
- **Variance:** `--repeats 3` runs each case three times per model; the report shows top-1 per repeat and the
  cases whose rank changed.
- **More models later:** run them into a new `--out` directory and combine with
  `uv run python -m genedoc.cli eval-report ../data/eval/m3-first ../data/eval/m3-more --out ../data/eval/combined.md`.
- **Baseline:** `baseline:phenotype` uses no model: it confirms the published HPO terms (perfect extraction) and
  takes the top 10 rare variants by phenotype score. It costs nothing and shows what the agent adds.
- **Speed:** runs go one at a time by default. `--jobs 3` runs three at once; the shared HTTP cache and the
  per-host limits keep gnomAD and NCBI within their rate limits. Expect about 2 minutes per run with Haiku.
- The evaluation cases go into their own database (`data/eval.sqlite`), not the UI's. To look at one in the UI,
  start the backend with `GENEDOC_DB=eval.sqlite`; each record's `db_case_id` names the case.

## Tests

```bash
cd backend && uv run pytest -q      # offline: scripted model, mocked APIs
```
