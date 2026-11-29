import { useCallback } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useAgent, UseAgentUpdate, useCopilotKit } from "@copilotkit/react-core/v2";
import { api, type CaseState } from "./api";

export const AGENT_ID = "genedoc";

const EMPTY: CaseState = { case_id: "", hpo_terms: [], candidates: [], report: [], variant_counts: {}, version: 0 };

/**
 * The case's shared state, as the agent last pushed it, plus helpers.
 * - `refresh()` reloads the state from the backend after a doctor edit and hands it to the agent,
 *   so the next run sees what the doctor changed.
 * - `ask(prompt)` sends a user message and runs the agent (used by the step buttons).
 */
export function useCase(caseId: string) {
  const { agent } = useAgent({
    agentId: AGENT_ID,
    updates: [UseAgentUpdate.OnStateChanged, UseAgentUpdate.OnRunStatusChanged],
  });
  const { copilotkit } = useCopilotKit();
  const qc = useQueryClient();
  const state = { ...EMPTY, ...((agent.state as Partial<CaseState>) ?? {}) };

  const refresh = useCallback(async () => {
    agent.setState(await api.state(caseId));
    qc.invalidateQueries({ queryKey: ["cases"] }); // counts in the case list
  }, [agent, caseId, qc]);

  const ask = useCallback(
    async (prompt: string) => {
      agent.addMessage({ id: crypto.randomUUID(), role: "user", content: prompt });
      await copilotkit.runAgent({ agent });
    },
    [agent, copilotkit],
  );

  return { state, refresh, ask, isRunning: agent.isRunning };
}
