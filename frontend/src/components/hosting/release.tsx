import { CircleCheck, CircleDashed, CircleOff, CircleX, LoaderCircle, Radio } from "lucide-react"

import type { Deployment } from "@/lib/api"
import { cn } from "@/lib/utils"

export type ServeState =
  "live" | "published" | "publishing" | "unpublished" | "failed" | "removed" | "none"

/** What hosting does with a deployment, in one word. */
export function serveState(deployment: Deployment): ServeState {
  if (deployment.is_live) return "live"
  if (deployment.status !== "ready" || deployment.release_status === null) return "none"
  if (deployment.release_status === "pending") return "publishing"
  if (deployment.release_status === "failed") return "failed"
  if (deployment.release_status === "removed") return "removed"
  return deployment.is_published ? "published" : "unpublished"
}

const STATES: Record<
  Exclude<ServeState, "none">,
  { label: string; icon: typeof Radio; tone: string }
> = {
  live: { label: "Live", icon: Radio, tone: "text-success" },
  published: { label: "Published", icon: CircleCheck, tone: "text-link" },
  publishing: {
    label: "Publishing",
    icon: LoaderCircle,
    tone: "text-link animate-spin motion-reduce:animate-none",
  },
  unpublished: { label: "Not published", icon: CircleDashed, tone: "text-muted-foreground" },
  failed: { label: "Could not publish", icon: CircleX, tone: "text-failure" },
  removed: { label: "Files removed", icon: CircleOff, tone: "text-muted-foreground" },
}

export function ServeLabel({
  deployment,
  className,
}: {
  deployment: Deployment
  className?: string
}) {
  const state = serveState(deployment)
  if (state === "none") return null
  const { label, icon: Icon, tone } = STATES[state]
  return (
    <span className={cn("inline-flex items-center gap-1.5 text-xs whitespace-nowrap", className)}>
      <Icon className={cn("size-3.5 shrink-0", tone)} aria-hidden="true" />
      {label}
    </span>
  )
}
