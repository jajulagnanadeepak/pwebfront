import {
  CircleCheck,
  CircleDashed,
  CircleSlash,
  CircleX,
  LoaderCircle,
  type LucideIcon,
} from "lucide-react"

import type { BuildStep, DeploymentStatus } from "@/lib/api"
import { cn } from "@/lib/utils"

const running = "text-link animate-spin motion-reduce:animate-none"

export const STATUS: Record<DeploymentStatus, { label: string; icon: LucideIcon; tone: string }> = {
  queued: { label: "Queued", icon: CircleDashed, tone: "text-muted-foreground" },
  cloning: { label: "Cloning", icon: LoaderCircle, tone: running },
  installing: { label: "Installing", icon: LoaderCircle, tone: running },
  building: { label: "Building", icon: LoaderCircle, tone: running },
  packaging: { label: "Packaging", icon: LoaderCircle, tone: running },
  ready: { label: "Ready", icon: CircleCheck, tone: "text-success" },
  failed: { label: "Failed", icon: CircleX, tone: "text-failure" },
  cancelled: { label: "Cancelled", icon: CircleSlash, tone: "text-muted-foreground" },
}

export function StatusLabel({
  status,
  className,
}: {
  status: DeploymentStatus
  className?: string
}) {
  const { label, icon: Icon, tone } = STATUS[status]
  return (
    <span className={cn("inline-flex items-center gap-2 text-sm whitespace-nowrap", className)}>
      <Icon className={cn("size-4 shrink-0", tone)} aria-hidden="true" />
      {label}
    </span>
  )
}

/** The pipeline a build moves through, for the progress row on the deployment page. */
export const PIPELINE: { status: DeploymentStatus; label: string }[] = [
  { status: "queued", label: "Queued" },
  { status: "cloning", label: "Clone" },
  { status: "installing", label: "Install" },
  { status: "building", label: "Build" },
  { status: "packaging", label: "Package" },
  { status: "ready", label: "Ready" },
]

export const STEP_LABEL: Record<BuildStep, string> = {
  setup: "Setup",
  clone: "Clone",
  detect: "Detect",
  install: "Install",
  build: "Build",
  package: "Package",
}
