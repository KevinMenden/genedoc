import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { CopilotChat, CopilotKitProvider, HttpAgent } from "@copilotkit/react-core/v2";
import { api } from "../lib/api";
import { TASKS } from "../lib/tasks";
import { AGENT_ID, useCase } from "../lib/useCase";
import { AgentRenderers } from "./AgentRenderers";
import { ClinicalPanel, PhenotypePanel } from "./CasePanels";
import { CandidatesPanel, ReportPanel, VariantsPanel } from "./ResultPanels";

/** One CopilotKit provider per case: the agent endpoint is case-scoped, so each case is its own AG-UI agent. */
export default function CaseWorkspace({ caseId }: { caseId: string }) {
  const agent = useMemo(() => new HttpAgent({ url: `/api/agent/${caseId}`, agentId: AGENT_ID, threadId: caseId }), [caseId]);
  return (
    <CopilotKitProvider key={caseId} selfManagedAgents={{ [AGENT_ID]: agent }} agentId={AGENT_ID} showDevConsole={false} enableInspector={false}>
      <Workspace caseId={caseId} />
    </CopilotKitProvider>
  );
}

type Tab = "candidates" | "variants" | "report";

function Workspace({ caseId }: { caseId: string }) {
  const c = useQuery({ queryKey: ["case", caseId], queryFn: () => api.case(caseId) });
  const { state, refresh, ask, isRunning } = useCase(caseId);
  const [tab, setTab] = useState<Tab>("candidates");

  useEffect(() => { refresh(); }, [refresh]);

  if (!c.data) return <div className="p-6 text-sm text-slate-400">Lade Fall …</div>;
  const counts = state.variant_counts;
  const tabs: [Tab, string][] = [
    ["candidates", `Kandidaten (${state.candidates.length})`],
    ["variants", `Varianten (${counts.annotated ?? 0}/${counts.total ?? 0} annotiert)`],
    ["report", "Befundbericht"],
  ];

  return (
    <div className="grid h-full min-h-0 grid-cols-[minmax(300px,1fr)_minmax(380px,1.3fr)_minmax(420px,1.6fr)]">
      <aside className="flex min-h-0 flex-col overflow-y-auto border-r border-slate-200">
        <ClinicalPanel c={c.data} onChanged={refresh} />
        <PhenotypePanel caseId={caseId} terms={state.hpo_terms} onChanged={refresh} />
      </aside>

      <main className="flex min-h-0 flex-col border-r border-slate-200 bg-white">
        <div className="flex flex-wrap gap-2 border-b border-slate-200 px-3 py-2">
          {TASKS.map((t) => (
            <button key={t.key} disabled={isRunning} onClick={() => ask(t.prompt)}
              className="rounded-md bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-40">
              {t.label}
            </button>
          ))}
          {isRunning && <span className="self-center text-xs text-slate-400 animate-pulse">Agent arbeitet …</span>}
        </div>
        <AgentRenderers caseId={caseId} onStateChanged={refresh} />
        <div className="min-h-0 flex-1">
          <CopilotChat agentId={AGENT_ID} threadId={caseId} labels={{ chatInputPlaceholder: "Frage zum Fall, z. B. „Passt die Vererbung zum Stammbaum?“" }} />
        </div>
      </main>

      <section className="flex min-h-0 flex-col bg-white">
        <nav className="flex border-b border-slate-200 text-xs">
          {tabs.map(([k, label]) => (
            <button key={k} onClick={() => setTab(k)}
              className={`px-3 py-2 font-medium ${tab === k ? "border-b-2 border-indigo-600 text-indigo-700" : "text-slate-500 hover:text-slate-800"}`}>
              {label}
            </button>
          ))}
        </nav>
        <div className="min-h-0 flex-1 overflow-y-auto bg-slate-50">
          {tab === "candidates" && <CandidatesPanel caseId={caseId} candidates={state.candidates} onChanged={refresh} />}
          {tab === "variants" && <VariantsPanel caseId={caseId} version={state.version} />}
          {tab === "report" && <ReportPanel caseId={caseId} sections={state.report} onChanged={refresh} />}
        </div>
      </section>
    </div>
  );
}
