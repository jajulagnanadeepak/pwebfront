"use client"

import { Radio, TriangleAlert } from "lucide-react"
import Link from "next/link"
import type { ReactNode } from "react"
import { toast } from "sonner"

import { Code, Details } from "@/components/details"
import { Confirm } from "@/components/forms/confirm"
import { HttpFallback, SiteAddress } from "@/components/hosting/site-address"
import { Panel, QueryView } from "@/components/states"
import { Time } from "@/components/time"
import { Button } from "@/components/ui/button"
import type { Hosting, Project } from "@/lib/api"
import { shortSha } from "@/lib/format"
import { useHosting, useRedeploy, useTakeOffline } from "@/lib/queries"
import { cn } from "@/lib/utils"

/** The site's state in a few words, never by colour alone. */
export function liveSummary(hosting: Hosting, project: Project): { title: string; detail: string } {
  if (project.is_fixture) {
    return {
      title: "Sample project",
      detail: "Sample builds have no files, so nothing is served for this project.",
    }
  }
  if (hosting.live) {
    return { title: `Live: deployment ${hosting.live.number}`, detail: "Serving visitors now." }
  }
  if (project.recent_builds.some((build) => build.status === "ready")) {
    return {
      title: "Offline",
      detail: "Nothing is served at this address. Make a deployment live to publish it.",
    }
  }
  return {
    title: "Not deployed yet",
    detail: "The first successful production build goes live here by itself.",
  }
}

function Production({ hosting, project }: { hosting: Hosting; project: Project }) {
  const redeploy = useRedeploy(project.slug)
  const offline = useTakeOffline(project.slug)
  const { live } = hosting
  const summary = liveSummary(hosting, project)

  return (
    <Panel>
      <div className="flex flex-wrap items-start justify-between gap-4 p-5">
        <div className="min-w-0 space-y-2">
          <p className="flex items-center gap-2 text-base font-medium">
            <Radio
              className={cn("size-4 shrink-0", live ? "text-success" : "text-muted-foreground")}
              aria-hidden="true"
            />
            {summary.title}
          </p>
          <p className="text-sm text-muted-foreground">{summary.detail}</p>
          <SiteAddress url={hosting.production_url} />
          {hosting.local && hosting.https && <HttpFallback url={hosting.production_http_url} />}
        </div>
        {!project.is_fixture && project.repository && (
          <div className="flex flex-wrap gap-2">
            <Button
              variant="outline"
              disabled={redeploy.isPending}
              onClick={() =>
                redeploy.mutateAsync(null).then(
                  (deployment) => toast.success(`Deployment ${deployment.number} queued`),
                  (error: unknown) =>
                    toast.error(error instanceof Error ? error.message : "Redeploy failed"),
                )
              }
            >
              Redeploy
            </Button>
            {live && (
              <Confirm
                trigger={<Button variant="outline">Take offline</Button>}
                title={`Take ${project.name} offline?`}
                description="Visitors to its addresses get a not-found page within seconds. Every deployment stays, and making one live again brings the site back."
                action="Take offline"
                onConfirm={async () => {
                  await offline.mutateAsync(undefined)
                  toast.success(`${project.name} is offline`)
                }}
              />
            )}
          </div>
        )}
      </div>
      {live && (
        <div className="border-t">
          <Details
            items={[
              [
                "Deployment",
                <Link key="deployment" href={`/deployments/${live.id}`} className="link">
                  Deployment {live.number}
                </Link>,
              ],
              [
                "Commit",
                live.commit_sha ? (
                  <span key="commit">
                    <Code>{shortSha(live.commit_sha)}</Code> {live.commit_message}
                  </span>
                ) : (
                  "Unknown"
                ),
              ],
              [
                "Live since",
                live.activated_at ? <Time key="since" iso={live.activated_at} /> : "Unknown",
              ],
              ...(live.url
                ? ([["Its own address", <SiteAddress key="own" url={live.url} />]] as [
                    string,
                    ReactNode,
                  ][])
                : []),
            ]}
          />
        </div>
      )}
      {!hosting.auto_publish && (
        <p className="border-t px-5 py-3 text-sm">
          Automatic publishing is paused, so new builds do not go live by themselves. Make one live
          by hand, or turn it on in{" "}
          <Link href={`/projects/${project.slug}/settings`} className="link">
            Settings
          </Link>
          .
        </p>
      )}
      {!hosting.agent_available && (
        <p role="status" className="flex gap-2 border-t px-5 py-3 text-sm">
          <TriangleAlert className="mt-0.5 size-4 shrink-0 text-failure" aria-hidden="true" />
          No hosting agent is running, so changes are not applied yet. Sites keep serving what they
          served. Start it with <Code>docker compose up --detach hosting</Code>.
        </p>
      )}
    </Panel>
  )
}

export function ProductionPanel({ project }: { project: Project }) {
  return (
    <QueryView query={useHosting(project.slug)}>
      {(hosting) => <Production hosting={hosting} project={project} />}
    </QueryView>
  )
}
