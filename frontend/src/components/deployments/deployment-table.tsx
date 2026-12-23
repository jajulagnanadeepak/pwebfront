import { GitBranch } from "lucide-react"
import Link from "next/link"

import type { ReactNode } from "react"

import { StatusLabel } from "@/components/deployments/status"
import { FixtureBadge } from "@/components/fixture-badge"
import { ServeLabel } from "@/components/hosting/release"
import { Panel } from "@/components/states"
import { Time } from "@/components/time"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import type { Deployment } from "@/lib/api"
import { duration, shortSha } from "@/lib/format"

export function DeploymentTable({
  deployments,
  showProject = true,
  actions,
}: {
  deployments: Deployment[]
  showProject?: boolean
  /** Extra controls for a row, such as Make live or Roll back. */
  actions?: (deployment: Deployment) => ReactNode
}) {
  return (
    <Panel className="overflow-hidden">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead className="pl-4">Deployment</TableHead>
            <TableHead>Status</TableHead>
            <TableHead className="hidden md:table-cell">Source</TableHead>
            <TableHead className="hidden sm:table-cell">Build time</TableHead>
            <TableHead className={actions ? undefined : "pr-4 text-right"}>Created</TableHead>
            {actions && (
              <TableHead className="pr-4 text-right">
                <span className="sr-only">Actions</span>
              </TableHead>
            )}
          </TableRow>
        </TableHeader>
        <TableBody>
          {deployments.map((deployment) => (
            <TableRow key={deployment.id}>
              <TableCell className="py-3 pl-4">
                <div className="flex items-center gap-2">
                  <Link
                    href={`/deployments/${deployment.id}`}
                    className="font-medium underline-offset-4 hover:underline"
                  >
                    {showProject ? deployment.project.name : "Deployment"} {deployment.number}
                  </Link>
                  {showProject && deployment.project.is_fixture && <FixtureBadge />}
                </div>
                <p className="text-xs text-muted-foreground">
                  {deployment.is_live ? "Live in production" : null}
                  {!deployment.is_live &&
                    (deployment.environment === "production" ? "Production" : "Preview")}
                  {deployment.trigger === "webhook" && " · push"}
                  {deployment.trigger === "redeploy" && " · redeploy"}
                </p>
              </TableCell>
              <TableCell>
                <StatusLabel status={deployment.status} />
                <ServeLabel deployment={deployment} className="mt-1 flex text-muted-foreground" />
              </TableCell>
              <TableCell className="hidden max-w-64 md:table-cell">
                <span className="flex items-center gap-1.5 font-mono text-xs">
                  <GitBranch className="size-3.5 shrink-0" aria-hidden="true" />
                  <span className="truncate">{deployment.branch}</span>
                  {deployment.commit_sha && (
                    <span className="text-muted-foreground">{shortSha(deployment.commit_sha)}</span>
                  )}
                </span>
                {deployment.commit_message && (
                  <p className="truncate text-xs text-muted-foreground">
                    {deployment.commit_message}
                  </p>
                )}
              </TableCell>
              <TableCell className="hidden tabular-nums sm:table-cell">
                {duration(deployment.duration_seconds)}
              </TableCell>
              <TableCell
                className={
                  actions ? "text-muted-foreground" : "pr-4 text-right text-muted-foreground"
                }
              >
                <Time iso={deployment.created_at} />
              </TableCell>
              {actions && (
                <TableCell className="pr-4 text-right">
                  <div className="flex justify-end gap-2">{actions(deployment)}</div>
                </TableCell>
              )}
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Panel>
  )
}
