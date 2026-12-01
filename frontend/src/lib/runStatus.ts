// What the agent is doing right now, for the status line above the chat.
// Fed by the agent's AG-UI events (see useCase) and by the human-in-the-loop card (waiting for the doctor).
import { useSyncExternalStore } from "react";

export type RunStatus = {
  /** Step started from a step button (TASKS key), or null for a chat message. */
  step: string | null;
  running: boolean;
  /** Tool the agent called last in this run. */
  tool: string | null;
  /** Set while the agent waits for the doctor, e.g. "HPO-Terme bestätigen". */
  waitingFor: string | null;
  startedAt: number | null;
};

const IDLE: RunStatus = { step: null, running: false, tool: null, waitingFor: null, startedAt: null };
let current = IDLE;
const listeners = new Set<() => void>();

export function setRunStatus(patch: Partial<RunStatus>) {
  current = { ...current, ...patch };
  listeners.forEach((l) => l());
}

export function resetRunStatus() {
  setRunStatus(IDLE);
}

export function useRunStatus(): RunStatus {
  return useSyncExternalStore(
    (l) => { listeners.add(l); return () => listeners.delete(l); },
    () => current,
  );
}

export const TOOL_LABELS: Record<string, string> = {
  get_case: "Fall lesen",
  hpo_search: "HPO-Suche",
  propose_hpo_terms: "HPO-Terme vorschlagen",
  confirm_hpo_terms: "HPO-Bestätigung",
  annotate_variants: "Varianten annotieren (VEP, gnomAD)",
  filter_variants: "Varianten filtern",
  rank_genes_by_phenotype: "Gene nach Phänotyp priorisieren",
  gene_disease_profile: "Gen-Krankheits-Profil",
  gnomad_variant: "gnomAD Variante",
  gnomad_gene_constraint: "gnomAD Constraint",
  clinvar_search: "ClinVar",
  pubmed_search: "PubMed-Suche",
  pubmed_fetch: "Publikationen lesen",
  acmg_classify: "ACMG berechnen",
  save_candidates: "Kandidaten speichern",
  write_report: "Befund schreiben",
};
