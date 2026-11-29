import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import Markdown from "react-markdown";
import { api, type Candidate, type ReportSection, type Variant } from "../lib/api";
import { AcmgBadge, Button, PmidLink, fmtAf } from "./ui";

// ---------------- candidates ----------------

export function CandidateCard({ c, caseId, onChanged }: { c: Candidate; caseId?: string; onChanged?: () => void }) {
  const [open, setOpen] = useState(c.rank === 1);
  const [note, setNote] = useState(c.doctor_note ?? "");
  const d = c.data;
  const review = async (status: Candidate["doctor_status"]) => {
    if (!caseId) return;
    await api.review(caseId, c.id, status, note || undefined);
    onChanged?.();
  };
  const border = c.doctor_status === "accepted" ? "border-emerald-400" : c.doctor_status === "rejected" ? "border-slate-200 opacity-60" : "border-slate-200";
  return (
    <div className={`rounded-lg border bg-white p-2 text-sm ${border}`}>
      <button className="flex w-full items-center gap-2 text-left" onClick={() => setOpen(!open)}>
        <span className="text-xs text-slate-400">#{c.rank}</span>
        <span className="font-semibold">{c.gene}</span>
        <span className="truncate font-mono text-xs text-slate-500">{d.hgvsc} {d.hgvsp && `(${d.hgvsp})`}</span>
        <span className="ml-auto"><AcmgBadge cls={c.acmg_class} points={c.acmg_points} /></span>
      </button>
      <div className="mt-1 text-xs text-slate-500">{[d.zygosity, d.inheritance, d.disease].filter(Boolean).join(" · ")}</div>
      {open && (
        <div className="mt-2 space-y-2 text-xs">
          <p className="text-slate-800">{d.summary}</p>
          {d.phenotype_fit && <p><b>Phänotyp:</b> {d.phenotype_fit}</p>}
          {d.inheritance_fit && <p><b>Vererbung:</b> {d.inheritance_fit}</p>}
          <table className="w-full">
            <tbody>
              {d.acmg_evidence.map((e) => (
                <tr key={e.code} className="border-t border-slate-100 align-top">
                  <td className="py-1 pr-2 font-mono font-semibold">{e.code}</td>
                  <td className="py-1">
                    {e.rationale}
                    {(e.pmids?.length || e.sources?.length) ? (
                      <div className="mt-0.5 flex flex-wrap gap-2">
                        {e.pmids?.map((p) => <PmidLink key={p} pmid={p} />)}
                        {e.sources?.map((s) => s.startsWith("http") ? <a key={s} href={s} target="_blank" rel="noreferrer" className="text-indigo-600 hover:underline">Quelle</a> : <span key={s} className="text-slate-400">{s}</span>)}
                      </div>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {d.acmg.warnings.length > 0 && <ul className="text-amber-700">{d.acmg.warnings.map((w) => <li key={w}>⚠ {w}</li>)}</ul>}
          {d.open_questions && d.open_questions.length > 0 && (
            <div><b>Offene Fragen:</b><ul className="list-disc pl-4">{d.open_questions.map((q) => <li key={q}>{q}</li>)}</ul></div>
          )}
          {caseId && (
            <div className="flex items-center gap-2 border-t border-slate-100 pt-2">
              <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="Notiz zur Bewertung" className="flex-1 rounded border border-slate-200 px-2 py-1" />
              <Button variant="primary" onClick={() => review("accepted")}>Akzeptieren</Button>
              <Button variant="danger" onClick={() => review("rejected")}>Verwerfen</Button>
              {c.doctor_status !== "pending" && <Button variant="ghost" onClick={() => review("pending")}>Zurücksetzen</Button>}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export function CandidatesPanel({ caseId, candidates, onChanged }: { caseId: string; candidates: Candidate[]; onChanged: () => void }) {
  if (!candidates.length) return <p className="p-3 text-sm text-slate-400">Noch keine Kandidaten. Starte Schritt 2.</p>;
  return <div className="space-y-2 p-3">{candidates.map((c) => <CandidateCard key={c.id} c={c} caseId={caseId} onChanged={onChanged} />)}</div>;
}

// ---------------- variants ----------------

type SortKey = "gene" | "impact" | "af" | "pos";
const IMPACT: Record<string, number> = { HIGH: 0, MODERATE: 1, LOW: 2, MODIFIER: 3 };

export function VariantTable({ rows, compact = false }: { rows: Variant[]; compact?: boolean }) {
  const [sort, setSort] = useState<SortKey>("impact");
  const sorted = useMemo(() => {
    const key = (v: Variant): number | string => {
      const a = v.annotation ?? {};
      if (sort === "gene") return a.gene ?? v.gene ?? "~";
      if (sort === "impact") return IMPACT[a.impact ?? "MODIFIER"] ?? 9;
      if (sort === "af") return a.gnomad?.af ?? -1;
      return `${v.chrom.padStart(2, "0")}:${String(v.pos).padStart(10, "0")}`;
    };
    return [...rows].sort((x, y) => (key(x) < key(y) ? -1 : key(x) > key(y) ? 1 : 0));
  }, [rows, sort]);
  const th = (k: SortKey, label: string) => (
    <th className="cursor-pointer px-1 py-1 text-left font-medium hover:text-indigo-600" onClick={() => setSort(k)}>{label}{sort === k && " ↓"}</th>
  );
  return (
    <table className="w-full text-[11px]">
      <thead className="sticky top-0 bg-slate-50 text-slate-500">
        <tr>{th("gene", "Gen")}<th className="px-1 text-left">HGVS</th>{th("impact", "Effekt")}<th className="px-1 text-left">Zyg.</th>{th("af", "gnomAD AF")}{!compact && <th className="px-1 text-left">Scores</th>}{!compact && th("pos", "Position")}</tr>
      </thead>
      <tbody>
        {sorted.map((v) => {
          const a = v.annotation ?? {};
          const impactColor = a.impact === "HIGH" ? "text-red-600" : a.impact === "MODERATE" ? "text-orange-600" : "text-slate-500";
          return (
            <tr key={v.variant_id} className="border-t border-slate-100 hover:bg-indigo-50/40">
              <td className="px-1 py-0.5 font-semibold">{a.gene ?? v.gene ?? "–"}</td>
              <td className="px-1 font-mono">{a.hgvsc?.split(":")[1] ?? `${v.ref}>${v.alt}`}<span className="text-slate-400"> {a.hgvsp?.split(":")[1]}</span></td>
              <td className={`px-1 ${impactColor}`}>{a.consequence?.replaceAll("_variant", "").replaceAll("_", " ") ?? (v.annotation ? "–" : "nicht annotiert")}</td>
              <td className="px-1">{v.zygosity === "heterozygous" ? "het" : v.zygosity === "homozygous" ? "hom" : v.zygosity === "hemizygous" ? "hemi" : "–"}</td>
              <td className="px-1 font-mono">{fmtAf(a.gnomad?.af)}</td>
              {!compact && (
                <td className="px-1 text-slate-500">
                  {a.revel !== undefined && <span>REVEL {Number(a.revel).toFixed(2)} </span>}
                  {a.cadd_phred !== undefined && <span>CADD {Number(a.cadd_phred).toFixed(0)} </span>}
                  {a.alphamissense?.am_class && <span>AM {a.alphamissense.am_class} </span>}
                  {a.ensembl_clin_sig && <span className="text-red-600">{a.ensembl_clin_sig.join(", ")}</span>}
                </td>
              )}
              {!compact && <td className="px-1 font-mono text-slate-400">{v.chrom}:{v.pos}</td>}
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

export function VariantsPanel({ caseId, version }: { caseId: string; version: number }) {
  const q = useQuery({ queryKey: ["variants", caseId, version], queryFn: () => api.variants(caseId) });
  const [gene, setGene] = useState("");
  const [maxAf, setMaxAf] = useState(1);
  const rows = (q.data ?? []).filter((v) => {
    const a = v.annotation ?? {};
    if (gene && !(a.gene ?? v.gene ?? "").toUpperCase().includes(gene.toUpperCase())) return false;
    return (a.gnomad?.af ?? 0) <= maxAf;
  });
  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center gap-2 border-b border-slate-100 p-2 text-xs">
        <input value={gene} onChange={(e) => setGene(e.target.value)} placeholder="Gen filtern" className="w-28 rounded border border-slate-200 px-2 py-0.5" />
        <label className="flex items-center gap-1">max AF
          <select value={maxAf} onChange={(e) => setMaxAf(Number(e.target.value))} className="rounded border border-slate-200">
            {[1, 0.05, 0.01, 0.001, 0.0001].map((x) => <option key={x} value={x}>{x === 1 ? "alle" : x}</option>)}
          </select>
        </label>
        <span className="ml-auto text-slate-400">{rows.length} / {q.data?.length ?? 0}</span>
      </div>
      <div className="flex-1 overflow-auto">
        {q.data && q.data.length === 0 ? <p className="p-3 text-sm text-slate-400">Kein VCF geladen.</p> : <VariantTable rows={rows} />}
      </div>
    </div>
  );
}

// ---------------- report ----------------

export function ReportPanel({ caseId, sections, onChanged }: { caseId: string; sections: ReportSection[]; onChanged: () => void }) {
  const [draft, setDraft] = useState(sections);
  const [dirty, setDirty] = useState(false);
  const [preview, setPreview] = useState(false);
  // Take the agent's new text unless the doctor has unsaved edits.
  useEffect(() => { if (!dirty) setDraft(sections); }, [sections, dirty]);

  async function save() {
    await api.saveReport(caseId, draft);
    setDirty(false);
    onChanged();
  }
  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center gap-2 border-b border-slate-100 p-2">
        <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-semibold text-amber-800">ENTWURF · Forschungsprototyp</span>
        <Button variant="ghost" onClick={() => setPreview(!preview)}>{preview ? "Bearbeiten" : "Vorschau"}</Button>
        <a className="text-xs text-indigo-600 hover:underline" href={`/api/cases/${caseId}/report.md`} target="_blank" rel="noreferrer">Export (Markdown)</a>
        <Button variant="primary" className="ml-auto" disabled={!dirty} onClick={save}>Speichern</Button>
      </div>
      <div className="flex-1 space-y-3 overflow-y-auto p-3">
        {draft.map((s, i) => (
          <div key={s.key}>
            <h3 className="mb-1 text-xs font-semibold text-slate-600">{s.title}</h3>
            {preview ? (
              <div className="prose-sm text-sm"><Markdown>{s.content || "_leer_"}</Markdown></div>
            ) : (
              <textarea
                value={s.content}
                onChange={(e) => { setDirty(true); setDraft(draft.map((x, j) => (j === i ? { ...x, content: e.target.value } : x))); }}
                className="min-h-20 w-full rounded border border-slate-200 px-2 py-1 text-sm leading-relaxed focus:outline-indigo-500"
                rows={Math.max(3, s.content.split("\n").length + 1)}
              />
            )}
          </div>
        ))}
      </div>
    </div>
  );
}
