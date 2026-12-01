import type { ReactNode } from "react";

export function Panel({ title, actions, children }: { title: string; actions?: ReactNode; children: ReactNode }) {
  return (
    <section className="flex min-h-0 flex-col border-b border-slate-200 bg-white">
      <header className="flex items-center gap-2 px-3 py-2">
        <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-500">{title}</h2>
        <div className="ml-auto flex items-center gap-2">{actions}</div>
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto px-3 pb-3">{children}</div>
    </section>
  );
}

const ACMG_STYLE: Record<string, string> = {
  Pathogenic: "bg-red-600 text-white",
  "Likely pathogenic": "bg-orange-500 text-white",
  "Uncertain significance": "bg-amber-200 text-amber-900",
  "Likely benign": "bg-sky-200 text-sky-900",
  Benign: "bg-sky-600 text-white",
};

const ACMG_DE: Record<string, string> = {
  Pathogenic: "pathogen (5)",
  "Likely pathogenic": "wahrsch. pathogen (4)",
  "Uncertain significance": "VUS (3)",
  "Likely benign": "wahrsch. benigne (2)",
  Benign: "benigne (1)",
};

export function AcmgBadge({ cls, points }: { cls: string; points?: number }) {
  return (
    <span className={`inline-flex items-center gap-1 whitespace-nowrap rounded px-1.5 py-0.5 text-[11px] font-semibold ${ACMG_STYLE[cls] ?? "bg-slate-200"}`}>
      {ACMG_DE[cls] ?? cls}
      {points !== undefined && <span className="font-normal opacity-80">{points} P</span>}
    </span>
  );
}

export function PmidLink({ pmid }: { pmid: string }) {
  return (
    <a className="text-indigo-600 hover:underline" href={`https://pubmed.ncbi.nlm.nih.gov/${pmid}/`} target="_blank" rel="noreferrer">
      PMID:{pmid}
    </a>
  );
}

export function fmtAf(af: number | null | undefined) {
  if (af === null || af === undefined) return "–";
  if (af === 0) return "0";
  return af < 0.0001 ? af.toExponential(1) : af.toFixed(4);
}

export function Button({ children, variant = "default", ...props }: React.ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "default" | "primary" | "ghost" | "danger" }) {
  const styles = {
    default: "border border-slate-300 bg-white hover:bg-slate-50 text-slate-700",
    primary: "bg-indigo-600 text-white hover:bg-indigo-500",
    ghost: "text-slate-500 hover:bg-slate-100",
    danger: "border border-red-200 text-red-700 hover:bg-red-50",
  }[variant];
  return (
    <button {...props} className={`rounded-md px-2 py-1 text-xs font-medium disabled:opacity-40 ${styles} ${props.className ?? ""}`}>
      {children}
    </button>
  );
}

const ext = { target: "_blank", rel: "noreferrer", className: "text-indigo-600 hover:underline" } as const;

/** Plain text with "PMID:12345" / "PMID 12345" turned into PubMed links. */
export function WithPmids({ text }: { text: string }) {
  const parts = text.split(/(PMID:?\s?\d{5,9})/g);
  return <>{parts.map((p, i) => {
    const m = p.match(/^PMID:?\s?(\d{5,9})$/);
    return m ? <PmidLink key={i} pmid={m[1]} /> : p;
  })}</>;
}

/** Markdown source with PMIDs turned into Markdown links, for react-markdown. */
export function linkPmidsMd(md: string) {
  return md.replace(/\[?PMID:?\s?(\d{5,9})\]?/g, (_m, id) => `[PMID:${id}](https://pubmed.ncbi.nlm.nih.gov/${id}/)`);
}

export function GeneLinks({ gene }: { gene: string }) {
  const g = encodeURIComponent(gene);
  return (
    <span className="inline-flex gap-1.5 text-[10px]">
      <a {...ext} href={`https://www.omim.org/search?search=${g}`} title={`OMIM: ${gene}`}>OMIM</a>
      <a {...ext} href={`https://www.ncbi.nlm.nih.gov/clinvar/?term=${g}%5Bgene%5D`} title={`ClinVar: ${gene}`}>ClinVar</a>
      <a {...ext} href={`https://gnomad.broadinstitute.org/gene/${g}?dataset=gnomad_r4`} title={`gnomAD: ${gene}`}>gnomAD</a>
    </span>
  );
}

/** Links for one variant: gnomAD by chrom-pos-ref-alt (GRCh38), ClinVar by HGVS. */
export function VariantLinks({ variantId, hgvsc }: { variantId: string; hgvsc?: string }) {
  return (
    <span className="inline-flex gap-1.5 text-[10px]">
      <a {...ext} href={`https://gnomad.broadinstitute.org/variant/${variantId}?dataset=gnomad_r4`}>gnomAD</a>
      {hgvsc && <a {...ext} href={`https://www.ncbi.nlm.nih.gov/clinvar/?term=${encodeURIComponent(hgvsc)}`}>ClinVar</a>}
    </span>
  );
}

export const STRENGTH_DE: Record<string, string> = {
  StandAlone: "eigenständig",
  VeryStrong: "sehr stark",
  Strong: "stark",
  Moderate: "mittel",
  Supporting: "unterstützend",
};
