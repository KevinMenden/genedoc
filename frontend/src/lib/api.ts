// Typed client for the GeneDoc backend.

export type CaseSummary = {
  id: string;
  title: string;
  source: string | null;
  status: string;
  updated_at: string;
  n_variants: number;
  n_hpo: number;
};

export type Case = {
  id: string;
  title: string;
  clinical_text: string;
  sex: string | null;
  age: string | null;
  family_history: string;
  source: string | null;
  status: string;
  agent_session_id: string | null;
};

export type HpoTerm = {
  hpo_id: string;
  label: string;
  label_de: string | null;
  status: "proposed" | "confirmed" | "excluded";
  excluded: number;
  evidence: string | null;
  source: string;
};

export type HpoHit = { hpo_id: string; label: string; label_de: string | null; definition: string };

export type Annotation = {
  gene?: string;
  consequence?: string;
  impact?: string;
  hgvsc?: string;
  hgvsp?: string;
  revel?: number;
  cadd_phred?: number;
  alphamissense?: { am_class?: string; am_pathogenicity?: number };
  spliceai?: Record<string, number>;
  ensembl_clin_sig?: string[];
  gnomad?: { af?: number | null; homozygotes?: number; found?: boolean };
  error?: string;
};

export type Variant = {
  variant_id: string;
  chrom: string;
  pos: number;
  ref: string;
  alt: string;
  genotype: string | null;
  zygosity: string | null;
  gene: string | null;
  annotation: Annotation | null;
  /** How well the gene's known disease phenotypes match the confirmed HPO terms (Resnik); 0 without terms. */
  phenotype_score?: number;
};

export type Evidence = { code: string; rationale: string; pmids?: string[]; sources?: string[] };

/** One code as the server's ACMG calculator counted it (backend services/acmg.py). */
export type AppliedCode = { code: string; criterion: string; strength: string; points: number; pathogenic: boolean };

export type Candidate = {
  id: string;
  rank: number;
  variant_id: string;
  gene: string;
  acmg_class: string;
  acmg_points: number;
  doctor_status: "pending" | "accepted" | "rejected";
  doctor_note: string | null;
  data: {
    hgvsc?: string;
    hgvsp?: string;
    zygosity?: string;
    disease?: string;
    inheritance?: string;
    inheritance_fit?: string;
    phenotype_fit?: string;
    summary: string;
    open_questions?: string[];
    acmg_evidence: Evidence[];
    acmg: { classification?: string; points?: number; applied?: AppliedCode[]; warnings: string[] };
  };
};

export type ReportSection = { key: string; title: string; content: string };
/** `agent_sections` is the agent's last draft, kept so the doctor can restore a section after editing it. */
export type Report = { sections: ReportSection[]; agent_sections: ReportSection[]; author: string; updated_at: string | null };

/** Shared agent state pushed by the backend as AG-UI STATE_SNAPSHOT events (see backend agent/state.py). */
export type CaseState = {
  case_id: string;
  hpo_terms: HpoTerm[];
  candidates: Candidate[];
  report: ReportSection[];
  variant_counts: { total?: number; annotated?: number };
  version: number;
};

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api${path}`, {
    ...init,
    headers: init?.body instanceof FormData ? init.headers : { "Content-Type": "application/json", ...init?.headers },
  });
  if (!res.ok) throw new Error(`${res.status} ${await res.text()}`);
  return res.json() as Promise<T>;
}

const json = (body: unknown) => JSON.stringify(body);

export const api = {
  health: () => req<{ ok: boolean; model: string; hpo_terms_loaded: number }>("/health"),
  cases: () => req<CaseSummary[]>("/cases"),
  createCase: (body: Partial<Case>) => req<Case>("/cases", { method: "POST", body: json(body) }),
  case: (id: string) => req<Case>(`/cases/${id}`),
  patchCase: (id: string, body: Partial<Case>) => req<Case>(`/cases/${id}`, { method: "PATCH", body: json(body) }),
  uploadVcf: (id: string, file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return req<{ variants: number }>(`/cases/${id}/vcf`, { method: "POST", body: fd });
  },
  importPhenopacket: (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return req<Case>(`/cases/import/phenopacket`, { method: "POST", body: fd });
  },
  hpoSearch: (q: string) => req<HpoHit[]>(`/hpo/search?q=${encodeURIComponent(q)}`),
  hpo: (id: string) => req<HpoTerm[]>(`/cases/${id}/hpo`),
  /** Omit `excluded` to keep the term's current flag (a confirmed negated finding stays negated). */
  setHpo: (id: string, hpo_id: string, status: HpoTerm["status"], excluded?: boolean) =>
    req<HpoTerm[]>(`/cases/${id}/hpo`, { method: "PUT", body: json({ hpo_id, status, excluded }) }),
  removeHpo: (id: string, hpo_id: string) => req<HpoTerm[]>(`/cases/${id}/hpo/${hpo_id}`, { method: "DELETE" }),
  variants: (id: string) => req<Variant[]>(`/cases/${id}/variants`),
  candidates: (id: string) => req<Candidate[]>(`/cases/${id}/candidates`),
  review: (id: string, cid: string, status: Candidate["doctor_status"], note?: string) =>
    req<Candidate[]>(`/cases/${id}/candidates/${cid}/review`, { method: "POST", body: json({ status, note }) }),
  report: (id: string) => req<Report>(`/cases/${id}/report`),
  saveReport: (id: string, sections: ReportSection[]) =>
    req<Report>(`/cases/${id}/report`, { method: "PUT", body: json({ sections }) }),
  state: (id: string) => req<CaseState>(`/cases/${id}/state`),
};
