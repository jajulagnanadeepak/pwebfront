"use client"

import { Info } from "lucide-react"

import { usePlatformInfo } from "@/lib/queries"

/** Says plainly when no build worker is running. Hidden while one reports in. */
export function EngineNotice() {
  const { data } = usePlatformInfo()
  if (!data || data.build_engine_available) return null
  return (
    <div className="flex gap-3 rounded-lg bg-muted p-4 text-sm">
      <Info className="mt-0.5 size-4 shrink-0 text-link" aria-hidden="true" />
      <p className="max-w-prose">
        <strong className="font-semibold">No build worker is running.</strong> Deployments wait in
        the queue until one starts. An administrator can start it with{" "}
        <code className="font-mono text-xs">docker compose up --detach worker</code>.
      </p>
    </div>
  )
}
