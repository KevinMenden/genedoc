import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { CopilotChat, CopilotKitProvider, HttpAgent } from "@copilotkit/react-core/v2";
import { api } from "../lib/api";
import { TASKS } from "../lib/tasks";
import { AGENT_ID, useCase } from "../lib/useCase";
import { TOOL_LABELS, useRunStatus } from "../lib/runStatus";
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
        <StepBar isRunning={isRunning} ask={ask} />
        <AgentRenderers caseId={caseId} terms={state.hpo_terms} onStateChanged={refresh} />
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
          {tab === "report" && <ReportPanel caseId={caseId} sections={state.report} version={state.version} onChanged={refresh} />}
        </div>
      </section>
    </div>
  );
}

/** Step buttons and one status line: which step runs, which tool the agent is calling, or that it waits for you. */
function StepBar({ isRunning, ask }: { isRunning: boolean; ask: (prompt: string, step: string) => void }) {
  const run = useRunStatus();
  const busy = isRunning || run.running;
  const blocked = busy || !!run.waitingFor;
  const stepLabel = TASKS.find((t) => t.key === run.step)?.label ?? "Chat-Anfrage";
  return (
    <div className="border-b border-slate-200 px-3 py-2">
      <div className="flex flex-wrap gap-2">
        {TASKS.map((t) => (
          <button key={t.key} disabled={blocked} onClick={() => ask(t.prompt, t.key)}
            title={run.waitingFor ? `Erst: ${run.waitingFor}` : busy ? "Der Agent arbeitet noch" : undefined}
            className={`rounded-md px-3 py-1.5 text-xs font-medium text-white disabled:opacity-40 ${
              run.step === t.key && (busy || run.waitingFor) ? "bg-indigo-800 ring-2 ring-indigo-300" : "bg-indigo-600 hover:bg-indigo-500"}`}>
            {t.label}
          </button>
        ))}
      </div>
      {run.waitingFor ? (
        <p role="status" className="mt-2 flex items-center gap-2 rounded bg-amber-50 px-2 py-1 text-xs text-amber-900">
          <span className="h-2 w-2 rounded-full bg-amber-500" />
          <b>Wartet auf dich:</b> {run.waitingFor} (im Chat unten)
        </p>
      ) : busy ? (
        <p role="status" className="mt-2 flex items-center gap-2 rounded bg-indigo-50 px-2 py-1 text-xs text-indigo-900">
          <span className="h-2 w-2 animate-pulse rounded-full bg-indigo-500" />
          <b>{stepLabel}</b> läuft
          {run.tool && <span className="text-indigo-700">· {TOOL_LABELS[run.tool] ?? run.tool} …</span>}
          <Elapsed since={run.startedAt} />
        </p>
      ) : null}
    </div>
  );
}

function Elapsed({ since }: { since: number | null }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);
  if (!since) return null;
  return <span className="ml-auto font-mono text-indigo-400">{Math.max(0, Math.round((now - since) / 1000))} s</span>;
}
