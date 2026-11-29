// Generative UI: how the agent's tool calls appear inside the chat, plus the human-in-the-loop HPO confirmation.
import { useState } from "react";
import { z } from "zod";
import { useDefaultRenderTool, useHumanInTheLoop, useRenderTool } from "@copilotkit/react-core/v2";
import { api, type Candidate, type Variant } from "../lib/api";
import { CandidateCard, VariantTable } from "./ResultPanels";
import { AcmgBadge, Button, PmidLink } from "./ui";

function parse<T>(result: string | undefined): T | undefined {
  if (!result) return undefined;
  try {
    return JSON.parse(result) as T;
  } catch {
    return undefined;
  }
}

function Card({ title, running, children }: { title: string; running?: boolean; children?: React.ReactNode }) {
  return (
    <div className="my-1 rounded-lg border border-slate-200 bg-white text-xs shadow-sm">
      <div className="flex items-center gap-2 border-b border-slate-100 px-2 py-1">
        <span className={`h-2 w-2 rounded-full ${running ? "animate-pulse bg-amber-400" : "bg-emerald-500"}`} />
        <span className="font-medium text-slate-700">{title}</span>
      </div>
      {children && <div className="max-h-80 overflow-auto p-2">{children}</div>}
    </div>
  );
}

const TOOL_LABELS: Record<string, string> = {
  get_case: "Fall gelesen",
  hpo_search: "HPO-Suche",
  annotate_variants: "Varianten annotiert (VEP, gnomAD)",
  rank_genes_by_phenotype: "Gene nach Phänotyp priorisiert",
  gene_disease_profile: "Gen-Krankheits-Profil",
  gnomad_variant: "gnomAD Variante",
  gnomad_gene_constraint: "gnomAD Constraint",
  clinvar_search: "ClinVar",
  pubmed_search: "PubMed-Suche",
  write_report: "Befund aktualisiert",
};

type FilterRow = { variant_id: string; gene: string; zygosity: string; hgvsc?: string; hgvsp?: string; consequence?: string; impact?: string; gnomad_af?: number | null; phenotype_score: number };
type PubmedRec = { pmid: string; title: string; year: string; first_author?: string; journal?: string };

export function AgentRenderers({ caseId, onStateChanged }: { caseId: string; onStateChanged: () => void }) {
  // Fallback card for every tool without its own renderer: name, arguments, raw result on demand.
  useDefaultRenderTool({
    render: ({ name, parameters, status, result }) => (
      <details className="my-1 rounded-lg border border-slate-200 bg-white text-xs">
        <summary className="flex cursor-pointer items-center gap-2 px-2 py-1">
          <span className={`h-2 w-2 rounded-full ${status !== "complete" ? "animate-pulse bg-amber-400" : "bg-emerald-500"}`} />
          <span className="font-medium text-slate-700">{TOOL_LABELS[name] ?? name}</span>
          <span className="truncate text-slate-400">{JSON.stringify(parameters)}</span>
        </summary>
        {result && <pre className="max-h-64 overflow-auto whitespace-pre-wrap border-t border-slate-100 p-2 font-mono text-[11px]">{result}</pre>}
      </details>
    ),
  });

  useRenderTool({
    name: "filter_variants",
    parameters: z.object({ max_af: z.number().optional(), min_impact: z.string().optional(), genes: z.array(z.string()).nullable().optional() }),
    render: ({ parameters, status, result }) => {
      const r = parse<{ n_passing: number; variants: FilterRow[] }>(result);
      const rows: Variant[] = (r?.variants ?? []).map((v) => {
        const [chrom, pos, ref, alt] = v.variant_id.split("-");
        return { variant_id: v.variant_id, chrom, pos: Number(pos), ref, alt, genotype: null, zygosity: v.zygosity, gene: v.gene,
          annotation: { gene: v.gene, hgvsc: v.hgvsc, hgvsp: v.hgvsp, consequence: v.consequence, impact: v.impact, gnomad: { af: v.gnomad_af } } };
      });
      return (
        <Card title={`Varianten gefiltert${r ? `: ${r.n_passing} übrig` : ""} (AF ≤ ${parameters.max_af ?? 0.01}, ab ${parameters.min_impact ?? "MODERATE"})`} running={status !== "complete"}>
          {rows.length > 0 && <VariantTable rows={rows} compact />}
        </Card>
      );
    },
  });

  useRenderTool({
    name: "propose_hpo_terms",
    parameters: z.object({ terms: z.array(z.object({ hpo_id: z.string(), evidence: z.string(), excluded: z.boolean().optional() })) }),
    render: ({ parameters, status }) => (
      <Card title={`${parameters.terms?.length ?? 0} HPO-Terme vorgeschlagen`} running={status !== "complete"}>
        <ul className="space-y-0.5">
          {(parameters.terms ?? []).map((t) => t && (
            <li key={t.hpo_id}><span className="font-mono text-slate-400">{t.hpo_id}</span> {t.excluded && <b>nicht: </b>}<i className="text-slate-500">„{t.evidence}“</i></li>
          ))}
        </ul>
      </Card>
    ),
  });

  useRenderTool({
    name: "acmg_classify",
    parameters: z.object({ codes: z.array(z.string()) }),
    render: ({ parameters, status, result }) => {
      const r = parse<{ classification: string; points: number }>(result);
      return (
        <Card title={`ACMG: ${(parameters.codes ?? []).join(", ")}`} running={status !== "complete"}>
          {r && <AcmgBadge cls={r.classification} points={r.points} />}
        </Card>
      );
    },
  });

  useRenderTool({
    name: "pubmed_fetch",
    parameters: z.object({ pmids: z.array(z.string()) }),
    render: ({ parameters, status, result }) => {
      const recs = parse<PubmedRec[]>(result) ?? [];
      return (
        <Card title={`${parameters.pmids?.length ?? 0} Publikationen gelesen`} running={status !== "complete"}>
          <ul className="space-y-1">
            {recs.map((p) => <li key={p.pmid}><PmidLink pmid={p.pmid} /> {p.first_author} {p.year}: {p.title}</li>)}
          </ul>
        </Card>
      );
    },
  });

  useRenderTool({
    name: "save_candidates",
    parameters: z.object({ candidates: z.array(z.object({ gene: z.string(), variant_id: z.string() }).passthrough()) }),
    render: ({ parameters, status, result }) => {
      const r = parse<{ saved: { id: string; rank: number; gene: string; acmg_class: string; acmg_points: number }[] }>(result);
      return (
        <Card title={`${parameters.candidates?.length ?? 0} Kandidaten gespeichert`} running={status !== "complete"}>
          <ul className="space-y-1">
            {(r?.saved ?? []).map((s) => (
              <li key={s.id} className="flex items-center gap-2"><span className="text-slate-400">#{s.rank}</span><b>{s.gene}</b><AcmgBadge cls={s.acmg_class} points={s.acmg_points} /></li>
            ))}
          </ul>
          {r && <p className="mt-1 text-slate-400">Details und Bewertung rechts unter „Kandidaten“.</p>}
        </Card>
      );
    },
  });

  // Human in the loop: the agent asks the doctor to confirm its proposed HPO terms before it analyses.
  useHumanInTheLoop({
    name: "confirm_hpo_terms",
    description:
      "Show the proposed HPO terms to the doctor and wait for confirmation. Returns the confirmed and rejected IDs. " +
      "Call this after propose_hpo_terms.",
    parameters: z.object({
      terms: z.array(z.object({ hpo_id: z.string(), label: z.string(), evidence: z.string().optional() })),
    }),
    render: ({ args, status, respond, result }) => <ConfirmHpo caseId={caseId} args={args} status={status} respond={respond} result={result} onDone={onStateChanged} />,
  }, [caseId]);

  return null;
}

function ConfirmHpo({ caseId, args, status, respond, result, onDone }: {
  caseId: string; args: Partial<{ terms: { hpo_id: string; label: string; evidence?: string }[] }>; status: string;
  respond?: (r: unknown) => Promise<void>; result?: string; onDone: () => void;
}) {
  const terms = (args.terms ?? []).filter(Boolean);
  const [selected, setSelected] = useState<Record<string, boolean>>({});
  const isOn = (id: string) => selected[id] ?? true;

  if (status === "complete") {
    const r = parse<{ confirmed: string[]; rejected: string[] }>(result);
    return <Card title={`Phänotyp bestätigt: ${r?.confirmed.length ?? 0} übernommen, ${r?.rejected.length ?? 0} verworfen`} />;
  }
  async function submit() {
    const confirmed = terms.filter((t) => isOn(t.hpo_id)).map((t) => t.hpo_id);
    const rejected = terms.filter((t) => !isOn(t.hpo_id)).map((t) => t.hpo_id);
    await Promise.all(confirmed.map((id) => api.setHpo(caseId, id, "confirmed")));
    await Promise.all(rejected.map((id) => api.removeHpo(caseId, id)));
    onDone();
    await respond?.({ confirmed, rejected });
  }
  return (
    <div className="my-1 rounded-lg border-2 border-indigo-300 bg-indigo-50/40 p-2 text-xs">
      <p className="mb-1 font-semibold text-indigo-900">Bitte HPO-Terme bestätigen</p>
      <ul className="space-y-1">
        {terms.map((t) => (
          <li key={t.hpo_id}>
            <label className="flex items-start gap-2">
              <input type="checkbox" checked={isOn(t.hpo_id)} onChange={(e) => setSelected({ ...selected, [t.hpo_id]: e.target.checked })} disabled={status !== "executing"} />
              <span><span className="font-mono text-slate-400">{t.hpo_id}</span> <b>{t.label}</b>{t.evidence && <i className="text-slate-500"> – „{t.evidence}“</i>}</span>
            </label>
          </li>
        ))}
      </ul>
      <Button variant="primary" className="mt-2" disabled={status !== "executing"} onClick={submit}>Übernehmen</Button>
    </div>
  );
}

export type { Candidate };
