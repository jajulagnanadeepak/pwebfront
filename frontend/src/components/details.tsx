import type { ReactNode } from "react"

/** A list of facts. Labels sit beside values on wide screens and above them on phones. */
export function Details({ items }: { items: [label: string, value: ReactNode][] }) {
  return (
    <dl className="divide-y text-sm">
      {items.map(([label, value]) => (
        <div
          key={label}
          className="grid gap-1 px-5 py-3 sm:grid-cols-[11rem_minmax(0,1fr)] sm:gap-4"
        >
          <dt className="text-muted-foreground">{label}</dt>
          <dd className="min-w-0 break-words">{value}</dd>
        </div>
      ))}
    </dl>
  )
}

export const Code = ({ children }: { children: ReactNode }) => (
  <code className="font-mono text-xs break-all">{children}</code>
)
