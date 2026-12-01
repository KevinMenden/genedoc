import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import Markdown from "react-markdown";
import { api, type AppliedCode, type Candidate, type Evidence, type ReportSection, type Variant } from "../lib/api";
import { AcmgBadge, Button, GeneLinks, PmidLink, STRENGTH_DE, VariantLinks, WithPmids, fmtAf, linkPmidsMd } from "./ui";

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
        <span className="ml-auto shrink-0"><AcmgBadge cls={c.acmg_class} points={c.acmg_points} /></span>
      </button>
      <div className="mt-1 text-xs text-slate-500">{[d.zygosity, d.inheritance, d.disease].filter(Boolean).join(" · ")}</div>
      {open && (
        <div className="mt-2 space-y-2 text-xs">
          <p className="text-slate-800"><WithPmids text={d.summary} /></p>
          {d.phenotype_fit && <p><b>Phänotyp:</b> {d.phenotype_fit}</p>}
          {d.inheritance_fit && <p><b>Vererbung:</b> {d.inheritance_fit}</p>}
          <AcmgEvidence evidence={d.acmg_evidence} applied={d.acmg.applied ?? []} cls={c.acmg_class} points={c.acmg_points} warnings={d.acmg.warnings} />
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-slate-500">
            <span>Gen: <GeneLinks gene={c.gene} /></span>
            <span>Variante: <VariantLinks variantId={c.variant_id} hgvsc={d.hgvsc?.split(" ")[0]} /></span>
          </div>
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

const ACMG_SCALE = "Pathogen ab 10 · wahrsch. pathogen 6–9 · VUS 0–5 · wahrsch. benigne −1 bis −6 · benigne ab −7";

/** Evidence codes as the server's calculator counted them: strength, points, the agent's rationale and sources. */
function AcmgEvidence({ evidence, applied, cls, points, warnings }: {
  evidence: Evidence[]; applied: AppliedCode[]; cls: string; points: number; warnings: string[];
}) {
  const byCode = Object.fromEntries(applied.map((a) => [a.code, a]));
  return (
    <div className="rounded border border-slate-200">
      <table className="w-full">
        <thead className="bg-slate-50 text-left text-[10px] uppercase tracking-wide text-slate-500">
          <tr><th className="px-1.5 py-1">Code</th><th className="px-1.5">Stärke</th><th className="px-1.5 text-right">Punkte</th><th className="px-1.5">Begründung und Quellen</th></tr>
        </thead>
        <tbody>
          {evidence.map((e) => {
            const a = byCode[e.code];
            const counted = !!a;
            return (
              <tr key={e.code} className={`border-t border-slate-100 align-top ${counted ? "" : "text-slate-400"}`}>
                <td className={`px-1.5 py-1 font-mono font-semibold ${a && !a.pathogenic ? "text-sky-700" : ""}`}>{e.code}</td>
                <td className="whitespace-nowrap px-1.5 py-1">{a ? STRENGTH_DE[a.strength] ?? a.strength : "nicht gezählt"}</td>
                <td className="px-1.5 py-1 text-right font-mono">{a ? (a.points > 0 ? `+${a.points}` : a.points) : "–"}</td>
                <td className="px-1.5 py-1">
                  <WithPmids text={e.rationale} />
                  {(e.pmids?.length || e.sources?.length) ? (
                    <div className="mt-0.5 flex flex-wrap gap-2">
                      {e.pmids?.map((p) => <PmidLink key={p} pmid={p} />)}
                      {e.sources?.map((s) => s.startsWith("http")
                        ? <a key={s} href={s} target="_blank" rel="noreferrer" className="text-indigo-600 hover:underline">Quelle</a>
                        : <span key={s} className="text-slate-400">{s}</span>)}
                    </div>
                  ) : null}
                </td>
              </tr>
            );
          })}
        </tbody>
        <tfoot>
          <tr className="border-t border-slate-200 bg-slate-50">
            <td className="px-1.5 py-1 font-semibold" colSpan={2}>Summe</td>
            <td className="px-1.5 py-1 text-right font-mono font-semibold">{points}</td>
            <td className="px-1.5 py-1"><AcmgBadge cls={cls} /> <span className="text-[10px] text-slate-400" title={ACMG_SCALE}>berechnet, nicht vom Modell</span></td>
          </tr>
        </tfoot>
      </table>
      {warnings.length > 0 && (
        <ul className="border-t border-amber-200 bg-amber-50 px-1.5 py-1 text-amber-800">{warnings.map((w) => <li key={w}>⚠ {w}</li>)}</ul>
      )}
    </div>
  );
}

// ---------------- variants ----------------

type SortKey = "phenotype" | "gene" | "impact" | "af" | "pos";
const IMPACT: Record<string, number> = { HIGH: 0, MODERATE: 1, LOW: 2, MODIFIER: 3 };
const geneOf = (v: Variant) => v.annotation?.gene ?? v.gene ?? "";

/** Sort value, ascending = "best first" for phenotype (high score) and impact (HIGH), as listed for AF and gene. */
function sortValue(v: Variant, key: SortKey): number | string {
  const a = v.annotation ?? {};
  if (key === "phenotype") return -(v.phenotype_score ?? 0);
  if (key === "gene") return geneOf(v) || "~";
  if (key === "impact") return IMPACT[a.impact ?? "MODIFIER"] ?? 9;
  if (key === "af") return a.gnomad?.af ?? -1; // absent from gnomAD first
  return `${v.chrom.padStart(2, "0")}:${String(v.pos).padStart(10, "0")}`;
}

export function VariantTable({ rows, compact = false, initialSort }: { rows: Variant[]; compact?: boolean; initialSort?: SortKey }) {
  const hasScores = rows.some((v) => (v.phenotype_score ?? 0) > 0);
  const [sort, setSort] = useState<{ key: SortKey; desc: boolean }>({ key: initialSort ?? (hasScores ? "phenotype" : "impact"), desc: false });
  const sorted = useMemo(() => {
    const cmp = (x: Variant, y: Variant) => {
      // Ties fall back to impact, then position, so the order is stable and meaningful.
      for (const k of [sort.key, "impact", "pos"] as SortKey[]) {
        const a = sortValue(x, k), b = sortValue(y, k);
        if (a !== b) return (a < b ? -1 : 1) * (k === sort.key && sort.desc ? -1 : 1);
      }
      return 0;
    };
    return [...rows].sort(cmp);
  }, [rows, sort]);
  const th = (k: SortKey, label: string, title?: string) => (
    <th className="cursor-pointer whitespace-nowrap px-1 py-1 text-left font-medium hover:text-indigo-600" title={title}
      onClick={() => setSort({ key: k, desc: sort.key === k ? !sort.desc : false })}>
      {label}{sort.key === k && (sort.desc ? " ↑" : " ↓")}
    </th>
  );
  return (
    <table className="w-full text-[11px]">
      <thead className="sticky top-0 bg-slate-50 text-slate-500">
        <tr>
          {th("gene", "Gen")}
          {th("phenotype", "Phänotyp", "Ähnlichkeit der bekannten Krankheitsbilder des Gens zu den bestätigten HPO-Termen (Resnik)")}
          <th className="px-1 text-left">HGVS</th>
          {th("impact", "Effekt")}
          <th className="px-1 text-left">Zyg.</th>
          {th("af", "gnomAD AF")}
          {!compact && <th className="px-1 text-left">Scores</th>}
          {!compact && th("pos", "Position")}
        </tr>
      </thead>
      <tbody>
        {sorted.map((v) => {
          const a = v.annotation ?? {};
          const gene = geneOf(v);
          const impactColor = a.impact === "HIGH" ? "text-red-600" : a.impact === "MODERATE" ? "text-orange-600" : "text-slate-500";
          return (
            <tr key={v.variant_id} className="border-t border-slate-100 align-top hover:bg-indigo-50/40">
              <td className="px-1 py-0.5">
                <div className="font-semibold">{gene || "–"}</div>
                {!compact && gene && <GeneLinks gene={gene} />}
              </td>
              <td className="px-1 font-mono">{v.phenotype_score ? v.phenotype_score.toFixed(2) : "–"}</td>
              <td className="px-1 font-mono">{a.hgvsc?.split(":")[1] ?? `${v.ref}>${v.alt}`}<span className="text-slate-400"> {a.hgvsp?.split(":")[1]}</span></td>
              <td className={`px-1 ${impactColor}`}>{a.consequence?.replaceAll("_variant", "").replaceAll("_", " ") ?? (v.annotation ? "–" : "nicht annotiert")}</td>
              <td className="px-1">{v.zygosity === "heterozygous" ? "het" : v.zygosity === "homozygous" ? "hom" : v.zygosity === "hemizygous" ? "hemi" : "–"}</td>
              <td className="px-1 font-mono">
                {fmtAf(a.gnomad?.af)}
                {!compact && <div><VariantLinks variantId={v.variant_id} hgvsc={a.hgvsc} /></div>}
              </td>
              {!compact && (
                <td className="px-1 text-slate-500">
                  {a.revel !== undefined && <span>REVEL {Number(a.revel).toFixed(2)} </span>}
                  {a.cadd_phred !== undefined && <span>CADD {Number(a.cadd_phred).toFixed(0)} </span>}
                  {a.alphamissense?.am_class && <span>AM {a.alphamissense.am_class} </span>}
                  {a.ensembl_clin_sig && <ClinSig values={a.ensembl_clin_sig} />}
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

/** Ensembl's colocated clinical significances: often a long mixed list, so the pathogenic ones first, two shown. */
function ClinSig({ values }: { values: string[] }) {
  const all = [...new Set(values.map((v) => v.replaceAll("_", " ")))];
  const rank = (v: string) => (/^pathogenic/.test(v) ? 0 : /likely pathogenic/.test(v) ? 1 : /uncertain/.test(v) ? 2 : 3);
  const sorted = all.sort((x, y) => rank(x) - rank(y));
  return (
    <span className={rank(sorted[0]) <= 1 ? "text-red-600" : "text-slate-500"} title={`Ensembl (ClinVar u. a.): ${all.join(", ")}`}>
      {sorted.slice(0, 2).join(", ")}{all.length > 2 && <span className="text-slate-400"> +{all.length - 2}</span>}
    </span>
  );
}

type VariantFilter = { genes: string; consequence: string; maxAf: number; minImpact: keyof typeof IMPACT | "ALL" };
const NO_FILTER: VariantFilter = { genes: "", consequence: "", maxAf: 1, minImpact: "ALL" };

function applyFilter(rows: Variant[], f: VariantFilter) {
  const genes = f.genes.toUpperCase().split(/[\s,;]+/).filter(Boolean);
  const cons = f.consequence.toLowerCase().trim();
  return rows.filter((v) => {
    const a = v.annotation ?? {};
    const gene = geneOf(v).toUpperCase();
    if (genes.length && !genes.some((g) => (genes.length > 1 ? gene === g : gene.includes(g)))) return false;
    if (cons && !(a.consequence ?? "").toLowerCase().replaceAll("_", " ").includes(cons)) return false;
    if (f.minImpact !== "ALL" && (IMPACT[a.impact ?? "MODIFIER"] ?? 9) > IMPACT[f.minImpact]) return false;
    return (a.gnomad?.af ?? 0) <= f.maxAf;
  });
}

export function VariantsPanel({ caseId, version }: { caseId: string; version: number }) {
  const q = useQuery({ queryKey: ["variants", caseId, version], queryFn: () => api.variants(caseId) });
  const [f, setF] = useState<VariantFilter>(NO_FILTER);
  const rows = useMemo(() => applyFilter(q.data ?? [], f), [q.data, f]);
  const input = "rounded border border-slate-200 px-2 py-0.5";
  return (
    <div className="flex h-full flex-col">
      <div className="flex flex-wrap items-center gap-2 border-b border-slate-100 p-2 text-xs">
        <input value={f.genes} onChange={(e) => setF({ ...f, genes: e.target.value })} placeholder="Gene, z. B. KMT2D KDM6A"
          title="Ein Gen (Teilstring) oder eine Liste, getrennt durch Leerzeichen oder Komma" className={`${input} w-40`} />
        <input value={f.consequence} onChange={(e) => setF({ ...f, consequence: e.target.value })} placeholder="Konsequenz, z. B. stop" className={`${input} w-32`} />
        <label className="flex items-center gap-1">ab Effekt
          <select value={f.minImpact} onChange={(e) => setF({ ...f, minImpact: e.target.value as VariantFilter["minImpact"] })} className="rounded border border-slate-200">
            <option value="ALL">alle</option><option value="HIGH">HIGH</option><option value="MODERATE">MODERATE</option><option value="LOW">LOW</option>
          </select>
        </label>
        <label className="flex items-center gap-1">max AF
          <select value={f.maxAf} onChange={(e) => setF({ ...f, maxAf: Number(e.target.value) })} className="rounded border border-slate-200">
            {[1, 0.05, 0.01, 0.001, 0.0001, 0].map((x) => <option key={x} value={x}>{x === 1 ? "alle" : x === 0 ? "nicht in gnomAD" : x}</option>)}
          </select>
        </label>
        {f !== NO_FILTER && <Button variant="ghost" onClick={() => setF(NO_FILTER)}>zurücksetzen</Button>}
        <span className="ml-auto text-slate-400">{rows.length} / {q.data?.length ?? 0}</span>
      </div>
      <div className="flex-1 overflow-auto">
        {q.data && q.data.length === 0 ? <p className="p-3 text-sm text-slate-400">Kein VCF geladen.</p> : <VariantTable rows={rows} />}
      </div>
    </div>
  );
}

// ---------------- report ----------------

/** The report: each section shown formatted (PMIDs linked) and edited in place. Saving goes through the REST
 * endpoint, which audits the changed sections; the agent's last draft stays available to restore. */
export function ReportPanel({ caseId, sections, version, onChanged }: { caseId: string; sections: ReportSection[]; version: number; onChanged: () => void }) {
  const rep = useQuery({ queryKey: ["report", caseId, version], queryFn: () => api.report(caseId) });
  const agentDraft = Object.fromEntries((rep.data?.agent_sections ?? []).map((s) => [s.key, s.content]));
  const [editing, setEditing] = useState<string | null>(null);

  async function saveSection(key: string, content: string) {
    await api.saveReport(caseId, sections.map((s) => (s.key === key ? { ...s, content } : s)));
    setEditing(null);
    onChanged();
  }
  const empty = sections.every((s) => !s.content.trim());
  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center gap-2 border-b border-amber-200 bg-amber-50 px-3 py-2">
        <span className="text-xs font-semibold text-amber-900" title="Forschungsprototyp: vom Agenten erstellt, von dir zu prüfen">⚠ Entwurf, nicht für den klinischen Gebrauch</span>
        <a className="ml-auto whitespace-nowrap text-xs text-indigo-600 hover:underline" href={`/api/cases/${caseId}/report.md`} target="_blank" rel="noreferrer">Export (Markdown)</a>
      </div>
      <div className="flex-1 space-y-3 overflow-y-auto p-3">
        {empty && <p className="text-sm text-slate-400">Noch kein Entwurf. Starte Schritt 3 oder schreibe selbst.</p>}
        {sections.map((s) => (
          <ReportSectionView key={s.key} s={s} agentText={agentDraft[s.key]} editing={editing === s.key}
            onEdit={() => setEditing(s.key)} onCancel={() => setEditing(null)} onSave={(c) => saveSection(s.key, c)} />
        ))}
      </div>
    </div>
  );
}

function ReportSectionView({ s, agentText, editing, onEdit, onCancel, onSave }: {
  s: ReportSection; agentText?: string; editing: boolean; onEdit: () => void; onCancel: () => void; onSave: (content: string) => Promise<void>;
}) {
  const [text, setText] = useState(s.content);
  const [saving, setSaving] = useState(false);
  useEffect(() => { if (!editing) setText(s.content); }, [s.content, editing]);
  const edited = agentText !== undefined && agentText !== s.content;
  const save = async (content: string) => { setSaving(true); try { await onSave(content); } finally { setSaving(false); } };
  return (
    <section className={`rounded-lg border bg-white p-2 ${editing ? "border-indigo-300" : "border-slate-200"}`}>
      <header className="mb-1 flex items-center gap-2">
        <h3 className="text-xs font-semibold text-slate-700">{s.title}</h3>
        {edited && <span className="rounded bg-sky-100 px-1 text-[10px] text-sky-800" title="weicht vom letzten Entwurf des Agenten ab">von dir bearbeitet</span>}
        <span className="ml-auto flex gap-1">
          {editing ? (
            <>
              <Button variant="ghost" onClick={onCancel} disabled={saving}>Abbrechen</Button>
              <Button variant="primary" onClick={() => save(text)} disabled={saving || text === s.content}>Speichern</Button>
            </>
          ) : (
            <>
              {edited && <Button variant="ghost" title="Den letzten Text des Agenten wiederherstellen" onClick={() => save(agentText!)} disabled={saving}>↺ Agent-Entwurf</Button>}
              <Button onClick={onEdit}>Bearbeiten</Button>
            </>
          )}
        </span>
      </header>
      {editing ? (
        <textarea autoFocus value={text} onChange={(e) => setText(e.target.value)}
          className="min-h-24 w-full rounded border border-slate-200 px-2 py-1 font-mono text-xs leading-relaxed focus:outline-indigo-500"
          rows={Math.max(4, text.split("\n").length + 1)} />
      ) : s.content.trim() ? (
        <div className="prose-sm text-sm leading-relaxed text-slate-800" onDoubleClick={onEdit}>
          <Markdown components={{ a: (p) => <a {...p} target="_blank" rel="noreferrer" className="text-indigo-600 hover:underline" /> }}>
            {linkPmidsMd(s.content)}
          </Markdown>
        </div>
      ) : (
        <button className="text-xs italic text-slate-400 hover:text-indigo-600" onClick={onEdit}>leer, zum Schreiben klicken</button>
      )}
    </section>
  );
}
