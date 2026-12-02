import { useCallback, useEffect } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useAgent, UseAgentUpdate, useCopilotKit } from "@copilotkit/react-core/v2";
import { api, type CaseState } from "./api";
import { resetRunStatus, setRunStatus } from "./runStatus";

export const AGENT_ID = "genedoc";

const EMPTY: CaseState = { case_id: "", hpo_terms: [], candidates: [], report: [], variant_counts: {}, version: 0 };

/**
 * The case's shared state, as the agent last pushed it, plus helpers.
 * - `refresh()` reloads the state from the backend after a doctor edit and hands it to the agent,
 *   so the next run sees what the doctor changed.
 * - `ask(prompt, step)` sends a user message and runs the agent (used by the step buttons).
 * - Run progress (running step, current tool) goes to the run-status store for the status line.
 */
export function useCase(caseId: string) {
  const { agent } = useAgent({
    agentId: AGENT_ID,
    updates: [UseAgentUpdate.OnStateChanged, UseAgentUpdate.OnRunStatusChanged],
  });
  const { copilotkit } = useCopilotKit();
  const qc = useQueryClient();
  const state = { ...EMPTY, ...((agent.state as Partial<CaseState>) ?? {}) };

  useEffect(() => {
    resetRunStatus();
    const sub = agent.subscribe({
      onRunInitialized: () => setRunStatus({ running: true, tool: null, startedAt: Date.now() }),
      onToolCallStartEvent: ({ event }) => setRunStatus({ tool: event.toolCallName }),
      // Keep the step while the agent waits for the doctor: the run continues after the confirmation.
      onRunFinalized: () => setRunStatus({ running: false, tool: null }),
      onRunFailed: () => setRunStatus({ running: false, tool: null }),
    });
    return () => { sub.unsubscribe(); resetRunStatus(); };
  }, [agent]);

  const refresh = useCallback(async () => {
    agent.setState(await api.state(caseId));
    qc.invalidateQueries({ queryKey: ["cases"] }); // counts in the case list
    qc.invalidateQueries({ queryKey: ["report", caseId] }); // agent draft for "restore"
  }, [agent, caseId, qc]);

  const ask = useCallback(
    async (prompt: string, step: string | null = null) => {
      setRunStatus({ step, waitingFor: null });
      agent.addMessage({ id: crypto.randomUUID(), role: "user", content: prompt });
      await copilotkit.runAgent({ agent });
    },
    [agent, copilotkit],
  );

  return { state, refresh, ask, isRunning: agent.isRunning };
}
