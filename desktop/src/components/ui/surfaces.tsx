import type { ComponentProps, ReactNode } from "react"
import { cn } from "../../lib"

export function Card({ className, ...props }: ComponentProps<"section">) {
  return <section className={cn("rounded-xl border border-border bg-card transition-colors duration-(--ui-fast)", className)} {...props} />
}

export function Skeleton({ className }: { className?: string }) {
  return <div aria-hidden className={cn("rounded-md bg-muted motion-safe:animate-pulse", className)} />
}

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return <label className="grid min-w-0 gap-1.5 text-sm text-muted-foreground">{label}{children}</label>
}

export function Toolbar({ children }: { children: ReactNode }) {
  return <div className="flex flex-wrap items-center gap-2">{children}</div>
}

export function Table({ headers, rows }: { headers: string[]; rows: ReactNode[][] }) {
  return <div className="overflow-auto rounded-xl border border-border bg-card">
    <table className="w-full border-collapse text-left text-sm">
      <thead className="bg-secondary text-xs text-muted-foreground"><tr>{headers.map(header =>
        <th key={header} scope="col" className="px-4 py-3 font-medium">{header}</th>,
      )}</tr></thead>
      <tbody>{rows.length ? rows.map((row, i) => <tr key={i} className="border-t border-border hover:bg-secondary">
        {row.map((cell, j) => <td key={j} className="px-4 py-3 align-top">{cell}</td>)}
      </tr>) : <tr><td colSpan={headers.length} className="px-4 py-6 text-muted-foreground">Nenhum registro.</td></tr>}</tbody>
    </table>
  </div>
}
