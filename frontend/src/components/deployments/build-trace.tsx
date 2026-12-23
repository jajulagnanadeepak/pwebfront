"use client"

import Link from "next/link"

import { STATUS } from "@/components/deployments/status"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { type DeploymentRef, isActive } from "@/lib/api"
import { duration, plural, timeAgo } from "@/lib/format"
import { cn } from "@/lib/utils"

const SLOTS = 24

/** Bar length as a percentage of its half, scaled to the slowest build shown. */
export function barLength(build: DeploymentRef, slowest: number): number {
  if (!build.duration_seconds || !slowest) return 8
  return Math.max(8, Math.round((build.duration_seconds / slowest) * 100))
}

export function traceSummary(builds: DeploymentRef[]): string {
  if (builds.length === 0) return "No deployments yet"
  const count = (status: string) => builds.filter((build) => build.status === status).length
  const running = builds.filter((build) => isActive(build.status)).length
  const parts = [`${count("ready")} ready`, `${count("failed")} failed`]
  if (running) parts.push(`${running} running`)
  const other = builds.length - count("ready") - count("failed") - running
  if (other) parts.push(`${other} did not run`)
  return `Last ${plural(builds.length, "deployment")}: ${parts.join(", ")}`
}

function Bar({ build, slowest }: { build: DeploymentRef; slowest: number }) {
  const length = `${barLength(build, slowest)}%`
  return (
    <span className="grid h-full w-full grid-rows-[2fr_1fr]" data-status={build.status}>
      <span className="flex items-end">
        {build.status === "ready" && (
          <span className="w-full rounded-t-[2px] bg-success" style={{ height: length }} />
        )}
      </span>
      <span className="flex items-start">
        {build.status === "failed" && (
          <span className="w-full rounded-b-[2px] bg-failure" style={{ height: length }} />
        )}
        {build.status !== "ready" && build.status !== "failed" && (
          <span className="h-[3px] w-full rounded-b-[2px] bg-muted-foreground" />
        )}
      </span>
    </span>
  )
}

/**
 * The project's recent builds, oldest on the left. Height is build time. Failed builds hang
 * below the line, so the result does not depend on seeing color.
 */
export function BuildTrace({
  builds,
  interactive = false,
  className,
}: {
  builds: DeploymentRef[]
  interactive?: boolean
  className?: string
}) {
  const ordered = [...builds].reverse()
  const slowest = Math.max(0, ...builds.map((build) => build.duration_seconds ?? 0))
  const empty = Array.from({ length: Math.max(0, SLOTS - ordered.length) })

  return (
    <div
      role={interactive ? "group" : "img"}
      aria-label={traceSummary(builds)}
      className={cn("relative flex h-14 justify-between gap-[2px]", className)}
    >
      <span className="absolute inset-x-0 top-2/3 h-px bg-border" aria-hidden="true" />
      {empty.map((_, index) => (
        <span key={`empty-${index}`} className="max-w-6 flex-1" />
      ))}
      {ordered.map((build) =>
        interactive ? (
          <Tooltip key={build.id}>
            <TooltipTrigger asChild>
              <Link
                href={`/deployments/${build.id}`}
                aria-label={`Deployment ${build.number}, ${STATUS[build.status].label}`}
                className="relative max-w-6 flex-1 rounded-[2px] hover:bg-accent"
              >
                <Bar build={build} slowest={slowest} />
              </Link>
            </TooltipTrigger>
            <TooltipContent>
              <p className="font-medium">
                Deployment {build.number}: {STATUS[build.status].label.toLowerCase()}
              </p>
              <p>
                {build.duration_seconds !== null && `${duration(build.duration_seconds)}, `}
                {timeAgo(build.created_at)}
              </p>
            </TooltipContent>
          </Tooltip>
        ) : (
          <span key={build.id} className="relative max-w-6 flex-1">
            <Bar build={build} slowest={slowest} />
          </span>
        ),
      )}
    </div>
  )
}
