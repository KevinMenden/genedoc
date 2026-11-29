import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./lib/api";
import CaseWorkspace from "./components/CaseWorkspace";
import { Button } from "./components/ui";

export default function App() {
  const qc = useQueryClient();
  const cases = useQuery({ queryKey: ["cases"], queryFn: api.cases });
  const health = useQuery({ queryKey: ["health"], queryFn: api.health });
  const [selected, setSelected] = useState<string | null>(null);
  const ppRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!selected && cases.data?.length) setSelected(cases.data[0].id);
  }, [cases.data, selected]);

  async function newCase() {
    const c = await api.createCase({ title: "Neuer Fall", clinical_text: "" });
    await qc.invalidateQueries({ queryKey: ["cases"] });
    setSelected(c.id);
  }
  async function importPp(f: File) {
    const c = await api.importPhenopacket(f);
    await qc.invalidateQueries({ queryKey: ["cases"] });
    setSelected(c.id);
  }

  return (
    <div className="flex h-screen flex-col">
      <header className="flex items-center gap-3 border-b border-slate-200 bg-slate-900 px-4 py-2 text-white">
        <span className="font-semibold tracking-tight">GeneDoc</span>
        <span className="rounded bg-amber-400/90 px-1.5 py-0.5 text-[10px] font-semibold text-slate-900">Forschungsprototyp · nur öffentliche/synthetische Daten</span>
        <span className="ml-auto text-xs text-slate-400">
          {health.data ? `Modell: ${health.data.model} · HPO: ${health.data.hpo_terms_loaded.toLocaleString("de-DE")} Terme` : "Backend nicht erreichbar"}
        </span>
      </header>
      <div className="flex min-h-0 flex-1">
        <nav className="flex w-56 shrink-0 flex-col border-r border-slate-200 bg-white">
          <div className="flex gap-1 p-2">
            <Button variant="primary" onClick={newCase}>+ Fall</Button>
            <input ref={ppRef} type="file" accept=".json" hidden onChange={(e) => e.target.files?.[0] && importPp(e.target.files[0])} />
            <Button onClick={() => ppRef.current?.click()} title="GA4GH Phenopacket (z. B. aus Phenopacket Store)">Phenopacket</Button>
          </div>
          <ul className="flex-1 overflow-y-auto">
            {cases.data?.map((c) => (
              <li key={c.id}>
                <button onClick={() => setSelected(c.id)}
                  className={`w-full border-l-2 px-3 py-2 text-left text-xs ${selected === c.id ? "border-indigo-600 bg-indigo-50" : "border-transparent hover:bg-slate-50"}`}>
                  <div className="line-clamp-2 font-medium text-slate-800">{c.title}</div>
                  <div className="text-slate-400">{c.n_variants} Varianten · {c.n_hpo} HPO</div>
                </button>
              </li>
            ))}
          </ul>
        </nav>
        <div className="min-w-0 flex-1">{selected ? <CaseWorkspace caseId={selected} /> : <p className="p-6 text-sm text-slate-400">Kein Fall ausgewählt.</p>}</div>
      </div>
    </div>
  );
}
