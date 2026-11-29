import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Case, type HpoHit, type HpoTerm } from "../lib/api";
import { Button, Panel } from "./ui";

/** Clinical information and VCF upload. Saves each field on blur. */
export function ClinicalPanel({ c, onChanged }: { c: Case; onChanged: () => void }) {
  const qc = useQueryClient();
  const [draft, setDraft] = useState(c);
  const fileRef = useRef<HTMLInputElement>(null);
  const [uploadMsg, setUploadMsg] = useState("");
  useEffect(() => setDraft(c), [c]);

  async function save(field: keyof Case) {
    if (draft[field] === c[field]) return;
    await api.patchCase(c.id, { [field]: draft[field] });
    qc.invalidateQueries({ queryKey: ["case", c.id] });
    qc.invalidateQueries({ queryKey: ["cases"] });
  }

  async function upload(f: File) {
    setUploadMsg("Lade …");
    try {
      const r = await api.uploadVcf(c.id, f);
      setUploadMsg(`${r.variants} Varianten importiert`);
      onChanged();
    } catch (e) {
      setUploadMsg(String(e));
    }
  }

  const field = "w-full rounded border border-slate-200 px-2 py-1 text-sm focus:outline-indigo-500";
  return (
    <Panel
      title="Klinische Angaben"
      actions={
        <>
          <span className="text-[11px] text-slate-400">{uploadMsg}</span>
          <input ref={fileRef} type="file" accept=".vcf,.gz" hidden onChange={(e) => e.target.files?.[0] && upload(e.target.files[0])} />
          <Button onClick={() => fileRef.current?.click()}>VCF hochladen</Button>
        </>
      }
    >
      <div className="space-y-2">
        <input className={`${field} font-medium`} value={draft.title} onChange={(e) => setDraft({ ...draft, title: e.target.value })} onBlur={() => save("title")} />
        <div className="flex gap-2">
          <select className={field} value={draft.sex ?? ""} onChange={(e) => setDraft({ ...draft, sex: e.target.value || null })} onBlur={() => save("sex")}>
            <option value="">Geschlecht</option>
            <option value="FEMALE">weiblich</option>
            <option value="MALE">männlich</option>
            <option value="OTHER_SEX">divers</option>
          </select>
          <input className={field} placeholder="Alter (z. B. P4Y)" value={draft.age ?? ""} onChange={(e) => setDraft({ ...draft, age: e.target.value })} onBlur={() => save("age")} />
        </div>
        <textarea className={`${field} h-40`} placeholder="Zuweisungsschreiben / Anamnese" value={draft.clinical_text} onChange={(e) => setDraft({ ...draft, clinical_text: e.target.value })} onBlur={() => save("clinical_text")} />
        <textarea className={`${field} h-16`} placeholder="Familienanamnese" value={draft.family_history} onChange={(e) => setDraft({ ...draft, family_history: e.target.value })} onBlur={() => save("family_history")} />
      </div>
    </Panel>
  );
}

function HpoChip({ t, caseId, onChanged }: { t: HpoTerm; caseId: string; onChanged: () => void }) {
  const act = async (fn: () => Promise<unknown>) => {
    await fn();
    onChanged();
  };
  const color = t.status === "confirmed" ? (t.excluded ? "border-slate-300 bg-slate-100 line-through" : "border-emerald-300 bg-emerald-50") : "border-amber-300 bg-amber-50";
  return (
    <li className={`rounded-md border px-2 py-1 text-xs ${color}`} title={t.evidence ?? ""}>
      <div className="flex items-center gap-1">
        <span className="font-mono text-[10px] text-slate-400">{t.hpo_id}</span>
        <span className="font-medium">{t.label_de ?? t.label}</span>
        <span className="ml-auto flex gap-1">
          {t.status === "proposed" && <Button variant="primary" onClick={() => act(() => api.setHpo(caseId, t.hpo_id, "confirmed", !!t.excluded))}>✓</Button>}
          <Button variant="ghost" onClick={() => act(() => api.removeHpo(caseId, t.hpo_id))}>✕</Button>
        </span>
      </div>
      {t.evidence && <div className="mt-0.5 italic text-slate-500">„{t.evidence}“</div>}
    </li>
  );
}

/** Phenotype: proposed terms to confirm, confirmed terms, and HPO search to add terms by hand. */
export function PhenotypePanel({ caseId, terms, onChanged }: { caseId: string; terms: HpoTerm[]; onChanged: () => void }) {
  const [q, setQ] = useState("");
  const hits = useQuery({ queryKey: ["hpo-search", q], queryFn: () => api.hpoSearch(q), enabled: q.length >= 3 });
  const proposed = terms.filter((t) => t.status === "proposed");
  const confirmed = terms.filter((t) => t.status !== "proposed");

  async function add(h: HpoHit, excluded = false) {
    await api.setHpo(caseId, h.hpo_id, "confirmed", excluded);
    setQ("");
    onChanged();
  }

  return (
    <Panel
      title={`Phänotyp (${confirmed.length} bestätigt)`}
      actions={proposed.length > 0 && (
        <Button variant="primary" onClick={async () => { await Promise.all(proposed.map((t) => api.setHpo(caseId, t.hpo_id, "confirmed", !!t.excluded))); onChanged(); }}>
          Alle {proposed.length} bestätigen
        </Button>
      )}
    >
      <div className="relative mb-2">
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="HPO suchen (deutsch oder englisch) …" className="w-full rounded border border-slate-200 px-2 py-1 text-sm" />
        {q.length >= 3 && hits.data && hits.data.length > 0 && (
          <ul className="absolute z-10 mt-1 max-h-72 w-full overflow-y-auto rounded-md border border-slate-200 bg-white shadow-lg">
            {hits.data.map((h) => (
              <li key={h.hpo_id} className="flex items-center gap-2 px-2 py-1 text-xs hover:bg-slate-50">
                <button className="flex-1 text-left" onClick={() => add(h)}>
                  <span className="font-mono text-slate-400">{h.hpo_id}</span> {h.label_de ?? h.label}
                  {h.label_de && <span className="text-slate-400"> · {h.label}</span>}
                </button>
                <Button variant="ghost" title="als ausgeschlossen erfassen" onClick={() => add(h, true)}>nicht vorhanden</Button>
              </li>
            ))}
          </ul>
        )}
      </div>
      {proposed.length > 0 && <h3 className="mb-1 text-[11px] font-semibold text-amber-700">Vorgeschlagen vom Agenten</h3>}
      <ul className="mb-2 space-y-1">{proposed.map((t) => <HpoChip key={t.hpo_id} t={t} caseId={caseId} onChanged={onChanged} />)}</ul>
      <ul className="space-y-1">{confirmed.map((t) => <HpoChip key={t.hpo_id} t={t} caseId={caseId} onChanged={onChanged} />)}</ul>
    </Panel>
  );
}
