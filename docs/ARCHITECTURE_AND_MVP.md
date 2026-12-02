# GeneDoc: architecture and MVP plan

GeneDoc is an agent that helps a German specialist in human genetics (Facharzt für Humangenetik) work up a
rare-disease case and draft the genetic report. This document fixes the architecture, defines a tightly
scoped first MVP, and says how to build it from the scaffold in this repository.

Status: research prototype for private testing on public and synthetic data only. No real patient data.
Regulation (IVDR, EU AI Act, GDPR) is deferred until that changes; see the background research report.

## 1. Principles

These come straight from the literature review and drive every design choice below.

1. **The doctor decides.** The agent gathers evidence, ranks and drafts. The doctor confirms phenotypes,
   accepts or rejects candidates and edits the report. Every decision is logged.
2. **Facts come from tools, not from the model.** Frequencies, ClinVar entries, gene-disease links and
   citations are fetched by tools. The report and candidate list can only cite PMIDs that a tool actually
   retrieved in this case (enforced server-side).
3. **The ACMG class is computed, never generated.** The model proposes evidence codes with a rationale and
   sources. A deterministic points calculator (Tavtigian 2020, ClinGen SVI rules) produces the class.
4. **Show evidence and uncertainty, not a verdict.** The UI shows tool calls, sources and scores next to
   every claim.
5. **German in, German out.** Referral letters and reports are German; HPO search works with German labels.
6. **Swappable model, pinned data.** The model is one setting. Every API response is cached on disk so runs
   are reproducible; later clinical use will need an EU-hosted or local model.

## 2. Architecture

```mermaid
flowchart LR
  subgraph Browser["Frontend: React + Vite + CopilotKit"]
    UI[Case workspace<br/>clinical text · phenotype · candidates · variants · report]
    Chat[CopilotChat<br/>streamed reasoning, tool-call cards]
    HITL[Human-in-the-loop<br/>confirm_hpo_terms]
  end

  subgraph Backend["Backend: FastAPI (Python)"]
    AGUI["/api/agent/{case}<br/>AG-UI endpoint"]
    REST["/api/cases/…<br/>REST for doctor edits"]
    Agent[Pydantic AI agent<br/>Claude Opus 5.5, or any model via OpenRouter]
    Tools[Genetics toolset<br/>15 tools]
    ACMG[ACMG points calculator]
    HPO[Local HPO index<br/>EN + DE labels]
    DB[(SQLite<br/>cases · HPO · variants · candidates · reports · runs · audit)]
    Cache[(HTTP cache)]
  end

  subgraph Public["Public APIs"]
    VEP[Ensembl VEP REST]
    GN[gnomAD v4 GraphQL]
    NCBI[ClinVar + PubMed E-utilities]
  end

  Chat & HITL <-- "AG-UI events (SSE)" --> AGUI
  UI -- "shared state (STATE_SNAPSHOT)" --- AGUI
  UI -- edits --> REST
  AGUI --> Agent --> Tools
  Tools --> ACMG & HPO & DB
  Tools --> Cache --> VEP & GN & NCBI
  REST --> DB
```

### Backend (`backend/genedoc`)

| Module | Role |
|---|---|
| `main.py` | FastAPI app. REST endpoints for cases, HPO, variants, candidates, report, export. `POST /api/agent/{case_id}` is the AG-UI endpoint, served by Pydantic AI's `AGUIAdapter`. |
| `agent/agent.py` | The Pydantic AI `Agent`: instructions, toolset, model selection and per-provider settings (for Anthropic: adaptive thinking with summarised reasoning streamed to the UI, effort, prompt caching; for OpenRouter: reasoning effort, routing, cost reporting), usage limits. `GENEDOC_MODEL=test` swaps in a scripted offline model. |
| `agent/tools.py` | The genetics toolset (below). Tools that change the case return a `ToolReturn` with an AG-UI `STATE_SNAPSHOT`, so the UI updates live. Invalid input raises `ModelRetry` with a hint the model can act on. |
| `agent/state.py` | `CaseState`, the shared state: HPO terms, candidates, report sections, variant counts. |
| `agent/prompts.py` | System prompt (German clinical genetics conventions, workflow, rules on evidence). |
| `services/` | Plain async clients and logic with no agent dependency: `hpo` (local ontology, German search, Resnik phenotype similarity), `vep`, `gnomad`, `ncbi` (ClinVar, PubMed), `acmg`, `vcf`, `phenopacket` (import and variant spiking), `http` (cache, rate limits, retries). |
| `cases.py`, `db.py` | SQLite access. The database is the source of truth; the shared state is a read model of it. |

**Agent tools**

| Step | Tools |
|---|---|
| Case and phenotype | `get_case`, `hpo_search`, `propose_hpo_terms` (validated against the ontology, stored as *proposed*) |
| Variants | `annotate_variants` (VEP + gnomAD), `filter_variants` (AF, impact, genes; sorted by phenotype match) |
| Knowledge | `rank_genes_by_phenotype`, `gene_disease_profile`, `gnomad_variant`, `gnomad_gene_constraint`, `clinvar_search`, `pubmed_search`, `pubmed_fetch` |
| Classification and output | `acmg_classify`, `save_candidates` (checks variants and PMIDs, computes class), `write_report` (checks PMIDs) |
| Frontend tool (human in the loop) | `confirm_hpo_terms`: defined in React, executed by the doctor |

### Frontend (`frontend/src`)

React + TypeScript + Vite + Tailwind, with CopilotKit v2 for the agent UI:

- **Three-column workspace.** Left: clinical text, VCF upload, phenotype list with HPO search. Middle: step
  buttons (1 Phänotyp, 2 Analyse, 3 Befund) and the `CopilotChat`. Right: candidates, variant table, report.
- **Shared state.** `useAgent` subscribes to the AG-UI state. Every `STATE_SNAPSHOT` from a tool updates the
  phenotype list, candidate cards and report draft while the agent works. Doctor edits go through REST and
  then `agent.setState(...)`, so the next run sees them.
- **Generative UI.** `useRenderTool` draws tool calls as cards in the chat: filtered variants as a table,
  ACMG results as badges, PubMed reads as citation lists, saved candidates with their computed class.
  `useDefaultRenderTool` covers the rest.
- **Human in the loop.** `useHumanInTheLoop` registers `confirm_hpo_terms`. The agent calls it, the doctor
  ticks terms in the chat and clicks *Übernehmen*, and the agent continues with the confirmed set.

### Technology choices

| Choice | Why | Alternative kept open |
|---|---|---|
| **Pydantic AI** for the agent | Kevin knows it; typed tools and dependencies; native AG-UI adapter; model-agnostic, which matters for a later EU-hosted or local model. | — |
| **Claude Opus 5.5** as model | Strongest tool use and German; adaptive thinking with readable summaries for the reasoning panel. | Any Pydantic AI model via `GENEDOC_MODEL`. **OpenRouter** (`openrouter:<vendor>/<model>`, one `OPENROUTER_API_KEY`) to compare models on the same cases; it routes only to endpoints that support every parameter sent (tool calling) and, by default, only to providers that don't store or train on prompts. Anthropic-only settings (adaptive thinking, effort, cache points) go to Anthropic only; through OpenRouter they become its `reasoning.effort` and cache options. |
| **AG-UI** between agent and UI | Open protocol: streaming text, reasoning, tool calls, shared state and frontend tools in one event stream. Decouples UI from agent framework. | — |
| **CopilotKit** in React | Shared state, generative UI and human-in-the-loop out of the box on top of AG-UI. | **assistant-ui** (Kevin knows it) can sit on the same AG-UI endpoint if CopilotKit gets in the way. |
| **FastAPI + SQLite + files** | Smallest thing that works locally; no login, no external services. | Postgres when there are several users. |
| **Public REST APIs + disk cache** | Zero setup for small test VCFs. | Local VEP and Exomiser for full exomes (MVP 2). |

**CopilotKit licensing note.** The scaffold connects CopilotKit straight to the Python AG-UI endpoint with
`selfManagedAgents`, so no Node runtime is needed. CopilotKit logs that this option belongs to its paid
Enterprise tier and asks for a license key in production. For private testing that is only a console
warning. Before anyone outside the team uses it, either get a key or add the open-source `CopilotRuntime`
(a small Node/Hono service that proxies to the same endpoint, passing the case ID as a forwarded property).

## 3. The first MVP

### Goal

On a public or synthetic case with a small VCF, the doctor can go from referral letter to a German draft
report in one sitting, and we can measure whether the causal variant was found.

### In scope (MVP 1)

| Case-flow step | MVP 1 behaviour |
|---|---|
| 1. Case input | Manual case (German letter + VCF upload) or import of a GA4GH phenopacket, whose causal variant is spiked into a background VCF. GRCh38, single sample, up to about 2,000 variants. |
| 2. Phenotyping | Agent proposes HPO terms with quotes from the letter, including excluded findings. Doctor confirms inline (HITL) or in the panel. German and English HPO search. |
| 3. Annotation and ranking | VEP REST + gnomAD v4 on all variants; filter by AF and impact; rank by HPO similarity of the gene. |
| 4. Candidate review | For the top candidates the agent checks gnomAD, ClinVar, gene-disease profile, constraint, and reads PubMed abstracts. Saves up to 10 ranked candidates. |
| 5. ACMG evidence | Codes with rationale and sources; class by the deterministic calculator; warnings for conflicts and retired codes. |
| 6. Draft report | Six German sections (Indikation, Klinische Angaben, Methode, Befund, Beurteilung, Empfehlung) from confirmed findings only; Markdown export. |
| 7. Doctor review | Accept or reject each candidate with a note; edit the report; every action in the audit table. |

### Out of scope for MVP 1

Whole exomes and genomes, trios and segregation, CNVs and structural variants, Exomiser, the doctor's own
report template and DOCX export, login and multi-user, server-side chat history, OMIM (licence), any real
patient data.

### Acceptance criteria

1. With a real API key, all three steps run end to end on the demo case and on 5 imported phenopackets.
2. Every PMID in a candidate or report was fetched in that case (enforced; verify by spot check).
3. Every ACMG class equals the calculator's output for the stored codes (enforced).
4. On a first set of 30 spiked Phenopacket Store cases: causal gene in top 1 / 3 / 10 reported, per case
   cost and run time recorded.
5. The doctor rates 10 draft reports (1–5) and we record minutes of editing per report.

## 4. How we start

### Already done (this scaffold)

- Backend with all tools, SQLite schema, deterministic ACMG, local HPO with German labels, phenopacket
  import and spiking, response cache. 25 tests, including end-to-end AG-UI runs with the offline model and through a mocked OpenRouter, and the full MVP flow with the offline model.
- Frontend workspace with CopilotKit chat, shared state, generative UI and the HITL confirmation, checked
  in a headless browser against the offline model.
- A synthetic German demo case (cystic fibrosis, compound heterozygous CFTR) with decoy variants, and the
  public Kabuki case described below.

Checked against the live APIs with the offline model (30 Nov 2026): VEP with plugins needs ~1 s per variant, so
it now gets small parallel batches; gnomAD allows ~10 requests/min and 25 variants per query, so it now gets
20-variant aliased queries.

First real run (1 Dec 2026, `openrouter:anthropic/claude-haiku-5.5`, all three steps, live APIs): KMT2D
p.Arg1252Ter at rank 1, ACMG class Pathogenic (PVS1, PM2_Supporting, PP4), all 6 report sections written,
observed HPO recall 11/12 and precision 11/14, excluded-term recall 6/12. 18 model requests, 775k input tokens
(707k from cache), 23k output, $0.027, 122 s. That run exposed two gaps in the test case, since fixed: the
letter named only 6 of the phenopacket's 12 excluded heart findings, and it gave −3,5 SD for a phenopacket term
(Severe short stature) that HPO defines as below −4 SD. The letter now names all 12 and says −4,5 SD (see
`letter_notes` in the case file; the phenopacket itself is unchanged). Rerun on the fixed case: KMT2D rank 1,
Pathogenic, 6/6 sections, observed recall 11/12 (this time "große Ohrläppchen" became Macrotia instead of Large
earlobe), precision 11/14 (the extras are delayed walking and speech, both in the letter), excluded recall 12/12;
$0.028, 129 s. One self-corrected tool validation retry (save_candidates).

### The first public case

`backend/demo/cases/PMID_25142838_P2.case.json` is the MVP's reference case: a 5-year-old girl with Kabuki
syndrome 1 from Phenopacket Store (KMT2D c.3754C>T, p.Arg1252Ter, heterozygous; PMID 25142838).

- **Input:** a synthetic German referral letter written from the published findings, including the normal
  echocardiography (12 excluded cardiac terms). HPO terms are *not* imported: the agent has to extract them.
- **VCF:** the causal variant spiked into 90 decoys (`backend/demo/background_decoys.vcf`): heterozygous
  Phenopacket Store variants from 80 autosomal-recessive genes (carrier status, as in a real exome) and 10
  dominant genes, built by `scripts/build_decoy_background.py`. All decoys are published disease variants, so
  variant-level evidence alone cannot find the answer; phenotype and inheritance have to.
- **Ground truth:** gene, variant and the phenopacket's HPO terms, stored with the case and never shown to
  the agent or the UI.

Offline check (`tests/test_mvp_flow.py`, scripted model, mocked VEP and gnomAD): with the published HPO terms
confirmed, KMT2D ranks first by phenotype among all 91 variants, the ACMG calculator gives *Pathogenic* for
PVS1 + PM2_Supporting + PP4, and the report sections are written.

### Test corpus (M2)

`backend/demo/cases/` holds 15 public cases: the Kabuki case above plus 14 more from Phenopacket Store (commit
`da874c8` of 1 Dec 2026, BSD 3-Clause, licence file kept in the folder). Each case has the same parts as the first one:
`*.json` (the phenopacket), `*.case.json` (German letter, family history, metadata) and its own background VCF
`backgrounds/*.vcf` (90 decoys from `scripts/build_decoy_background.py`, one seed per case, the causal gene and,
for look-alike pairs such as FBN1 and TGFBR2, its sibling genes left out).

| Case | Disease | Gene | Genotype | Observed / excluded terms | Difficulty | Held out |
|---|---|---|---|---|---|---|
| PMID_17661815_Patient_B_III_3 | CHARGE syndrome | CHD7 | het | 12 / 7 | medium | |
| PMID_19875893_2_year_old_Polish_girl | Loeys-Dietz syndrome 2 | TGFBR2 | het | 15 / 10 | hard | |
| PMID_21300488_girl_II_4 | Rett syndrome | MECP2 | het (X) | 14 / 1 | easy | |
| PMID_24665001_Patient_2 | Progeroid fibrillinopathy (Marfan lipodystrophy) | FBN1 | het | 13 / 7 | easy | |
| PMID_25142838_P2 | Kabuki syndrome 1 | KMT2D | het | 12 / 12 | easy | |
| PMID_28074573_ST1 | Noonan syndrome 1 | PTPN11 | het | 13 / 10 | easy | |
| PMID_28841907_boy | Stickler syndrome 1 | COL2A1 | het | 16 / 4 | medium | |
| PMID_30246735_newborn | Cornelia de Lange syndrome 1 | NIPBL | het | 13 / 9 | medium | |
| PMID_35190816_STX_20887364_Subject_1655 | Developmental and epileptic encephalopathy 4 | STXBP1 | het | 8 / 0 | hard | |
| PMID_39641471_P3_USA | Ehlers-Danlos, dermatosparaxis type | ADAMTS2 | hom | 17 / 8 | easy | |
| PMID_41694855_Case_presentation | Gaucher disease type III | GBA1 | hom | 9 / 1 | hard | 2026-01 |
| PMID_41757399_Case_Presentation | Wiskott-Aldrich syndrome | WAS | hemi (X) | 23 / 4 | easy | 2026-02 |
| PMID_42243079_patient | Cleidocranial dysplasia | RUNX2 | het | 10 / 6 | hard | 2026-06 |
| PMID_42824340_Case_presentation | Ataxia-telangiectasia | ATM | hom | 19 / 6 | hard | 2026-09 |
| PMID_43081268_Case_History | Fanconi anemia D2 | FANCD2 | hom | 19 / 6 | hard | 2026-11 |

- **Difficulty** comes from the offline phenotype ranking with the published observed HPO terms over the 91 genes
  of the VCF: *easy* is rank 1 with a score margin of at least 0.9 over the next gene, *medium* rank 1 with a margin
  of 0.3 to 0.9, *hard* a margin below 0.3 or not rank 1. STXBP1 is the one case that is not first (rank 3 behind
  PIGA and SCN2A, a realistic outcome for a non-specific epilepsy phenotype). The numbers are in each case's
  `letter_notes`; they use the HPO annotations of 1 Dec 2026 and can move with new HPO releases.
- **Held out** means the paper appeared in 2026, after the training data of the models tested so far. The cutoff of
  a given model is not known exactly; `published` in each case file allows a different split later.
- **Letters** are written by hand from the phenopacket only. Every observed and every excluded term has an entry in
  the case's `letter_terms` (HPO id to the German phrase in the letter), and `tests/test_corpus.py` checks that the
  phrases occur, that the excluded ones are negated, and that no term is missing. Numeric values follow the HPO
  definitions (for example −2,6 SD for *Short stature*, below −2 SD; −2,5 SD for *Mild short stature*; high myopia
  beyond −6 dpt). Where the paper and the phenopacket disagree (ATM: IgM), the letter follows the phenopacket. Family
  history is synthetic unless the paper says otherwise; `letter_notes` lists the choices per case.
- **Tests:** `tests/test_corpus.py` (letters, files, offline phenotype ranking: rank 1 unless hard, hard cases in the top
  5) and `tests/test_mvp_flow.py` (the offline scripted run from letter to report for every case, mocked VEP and gnomAD).
- **Adding a case:** copy the phenopacket into `backend/demo/cases/`, build its background with
  `scripts/build_decoy_background.py PHENOPACKET_STORE HPO_REFERENCE backgrounds/ID.vcf --exclude GENE --seed N`,
  write `ID.case.json` like the existing ones (`letter_terms`, `letter_notes`, `published`, `difficulty`,
  `held_out`) and run the tests. Compound heterozygous cases are not in the corpus yet (the importer takes one
  variant per case).

### Headless runner and scoring

```bash
cd backend
python -m genedoc.cli list                     # case ids
python -m genedoc.cli run CASE_ID              # phenotype -> analyse -> report, prints tool calls and score
python -m genedoc.cli score CASE_ID
```

The runner simulates the doctor by confirming every proposed HPO term after step 1. The score reports HPO
recall and precision against the phenopacket (an ancestor or descendant counts as a match), recall of
excluded findings, the rank of the causal gene and variant, its computed ACMG class, and how many report
sections were filled, plus tokens and run time.

### Evaluation harness (M3)

`python -m genedoc.cli eval --models MODEL ...` (code in `backend/genedoc/evaluation.py`, run guide in
`docs/RUNNING.md` section 5) runs every corpus case, or a subset, on each model, optionally several times. Each
run seeds a fresh copy of the case into `data/eval.sqlite`, runs the three steps headlessly and scores it. Per run
it records: causal gene rank (top 1 / 3 / 10 / not found) and the rank of each causal variant (so compound
heterozygous cases can require both hits), observed HPO recall and precision, excluded-term recall and precision,
polarity errors (a negated finding extracted as present or the reverse), the computed ACMG class against the
published one (exact and P/LP), report sections filled, tokens, OpenRouter cost, run time, tool validation
retries by tool, and errors, together with the git commit and a prompt version (hash of the system prompt, step
prompts and tool definitions). The report aggregates per model, separately for the held-out 2026 cases, by
difficulty, per case, and across repeats. A batch resumes from its `results.jsonl`, and `eval-report` combines
batches. `baseline:phenotype` ranks by phenotype alone with the published HPO terms, as a reference point.
Tool results come from the HTTP cache on a rerun, so a fixed model, prompt and corpus see the same evidence and
only the model's own variation remains; `--repeats` measures it. `tests/test_evaluation.py` checks the harness
offline with scripted models whose scores are known.

**Results:** not run with live models yet. The first comparison (Haiku 5.5, Sonnet 5.5, Gemini 3.8 Flash and
the phenotype baseline on all 15 cases) and the recommended default model go here. It also answers acceptance
criterion 4 (top 1 / 3 / 10 with cost and run time) on 15 cases instead of 30.

### Milestones

| # | Milestone | Work | Status |
|---|---|---|---|
| M1 | First real runs | Run the public case with the real model and the live public APIs; fix what the live APIs return differently; tune the prompt. | First run done with Haiku 5.5 via OpenRouter (KMT2D rank 1, Pathogenic); next, compare models. Needs a session with network access to the three APIs (the `genedoc` cloud environment allows them) and an Anthropic or OpenRouter API key, or a run on a local machine. |
| M2 | Test corpus | Import more Phenopacket Store cases with generated German letters; realistic GIAB backgrounds; held-out set after the model's training cutoff. | Done for 15 decoy-background cases (5 held out); GIAB backgrounds not tried. |
| M3 | Evaluation harness | Run the headless runner over the corpus; aggregate top-1/3/10, HPO recall, ACMG agreement, cost. | Harness done and tested offline (`cli eval`); first live comparison of Haiku, Sonnet and Gemini still to run. |
| M4 | Doctor sessions | 20–30 cases with the Humangenetiker; collect the real report structure; log edits and ratings. | Not started. |

### MVP 2 (after MVP 1 is measured)

Exomiser in a container (needs about 100 GB of data) plus local VEP for whole exomes, with PhEval to compare
against Exomiser alone; trios and de-novo logic; the doctor's report template and DOCX export; server-side
conversation history (a SQLite `ConversationStore`); CopilotRuntime instead of `selfManagedAgents`;
literature evidence extraction for PS3, PS4, PM3 and PP1 from full text; reanalysis of unsolved cases.

## 5. Running it

See the README. In short: `scripts/fetch_reference_data.sh`, copy `.env.example` to `.env`, then either
`docker compose up` or run `uvicorn` and `npm run dev` directly. `GENEDOC_MODEL=test` runs the whole UI
without an API key.

## 6. Open questions

1. What report structure does the doctor use today? One anonymised example report would fix the output.
2. Which success measure matters most to the doctor: ranking accuracy, time saved, or report quality?
3. Should a local open-weight model be benchmarked from the start, given a clinical version will need one?
4. CopilotKit licence key, or the open-source runtime, before anyone outside the team uses it?
