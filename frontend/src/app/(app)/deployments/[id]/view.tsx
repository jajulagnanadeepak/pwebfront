"use client"

import { STEP_LABEL } from "@/components/deployments/status"
import { Check, Download, LoaderCircle } from "lucide-react"
import Link from "next/link"
import { useParams } from "next/navigation"
import type { ReactNode } from "react"
import { toast } from "sonner"

import { Code, Details } from "@/components/details"
import { EngineNotice } from "@/components/deployments/engine-notice"
import { PIPELINE, StatusLabel } from "@/components/deployments/status"
import { FixtureBadge } from "@/components/fixture-badge"
import { Confirm } from "@/components/forms/confirm"
import { DeploymentActions } from "@/components/hosting/deployment-actions"
import { ServeLabel } from "@/components/hosting/release"
import { SiteAddress } from "@/components/hosting/site-address"
import {
  DetailLoading,
  EmptyState,
  PageHeader,
  Panel,
  QueryView,
  Section,
} from "@/components/states"
import { Time } from "@/components/time"
import { Button } from "@/components/ui/button"
import { type BuildPlan, type DeploymentDetail, isActive, type PlanSource } from "@/lib/api"
import { duration, fileSize, plural } from "@/lib/format"
import { useCancelBuild, useDeployment, useHosting } from "@/lib/queries"
import { cn } from "@/lib/utils"

/** Where a build stands: done steps, the current one, and the ones still ahead. */
export function Progress({ deployment }: { deployment: DeploymentDetail }) {
  const current = PIPELINE.findIndex((step) => step.status === deployment.status)
  const stopped = deployment.status === "failed" || deployment.status === "cancelled"
  return (
    <ol
      aria-label="Build progress"
      className="flex flex-wrap items-center gap-x-1 gap-y-2 text-sm text-muted-foreground"
    >
      {PIPELINE.map((step, index) => {
        const done = deployment.status === "ready" || (current >= 0 && index < current)
        const now = index === current && deployment.status !== "ready"
        return (
          <li key={step.status} className="flex items-center gap-1">
            {index > 0 && <span className="mx-1 h-px w-4 bg-border" aria-hidden="true" />}
            <span
              className={cn(
                "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5",
                done && "border-success/40 text-foreground",
                now && "border-link text-foreground",
              )}
              aria-current={now ? "step" : undefined}
            >
              {done && <Check className="size-3.5 text-success" aria-hidden="true" />}
              {now && step.status !== "queued" && (
                <LoaderCircle
                  className="size-3.5 animate-spin text-link motion-reduce:animate-none"
                  aria-hidden="true"
                />
              )}
              {step.label}
              {done && <span className="sr-only"> (done)</span>}
            </span>
          </li>
        )
      })}
      {stopped && (
        <li className="ml-2">
          <StatusLabel status={deployment.status} className="text-foreground" />
        </li>
      )}
    </ol>
  )
}

const SOURCE_LABEL: Record<PlanSource, string> = {
  detected: "detected",
  project: "project setting",
  none: "",
}

function PlanValue({
  plan,
  field,
  value,
  code = true,
}: {
  plan: BuildPlan
  field: keyof BuildPlan["sources"]
  value: string | null
  code?: boolean
}) {
  const source = plan.sources[field]
  return (
    <span className="flex flex-wrap items-baseline gap-x-2">
      {value ? code ? <Code>{value}</Code> : value : <span>None</span>}
      {source && SOURCE_LABEL[source] && (
        <span className="text-xs text-muted-foreground">{SOURCE_LABEL[source]}</span>
      )}
    </span>
  )
}

export function Plan({ plan }: { plan: BuildPlan }) {
  return (
    <Panel>
      <Details
        items={[
          ["Framework", plan.framework_label],
          ["Package manager", plan.package_manager ?? "None"],
          [
            "Node.js",
            <PlanValue
              key="node"
              plan={plan}
              field="node_version"
              value={plan.node_version}
              code={false}
            />,
          ],
          [
            "Install command",
            <PlanValue
              key="install"
              plan={plan}
              field="install_command"
              value={plan.install_command}
            />,
          ],
          [
            "Build command",
            <PlanValue key="build" plan={plan} field="build_command" value={plan.build_command} />,
          ],
          [
            "Output folder",
            <PlanValue
              key="output"
              plan={plan}
              field="output_directory"
              value={plan.output_directory}
            />,
          ],
          ["App folder", <Code key="root">{plan.root_directory}</Code>],
        ]}
      />
      {(plan.warnings.length > 0 || plan.unsupported) && (
        <ul className="space-y-1 border-t px-5 py-3 text-sm">
          {plan.unsupported && <li className="text-failure">{plan.unsupported}</li>}
          {plan.warnings.map((warning) => (
            <li key={warning}>Warning: {warning}</li>
          ))}
        </ul>
      )}
    </Panel>
  )
}

function Actions({ deployment }: { deployment: DeploymentDetail }) {
  const cancel = useCancelBuild(deployment.id)
  const running = isActive(deployment.status)
  if (deployment.status !== "queued" && !running) return null
  if (deployment.cancel_requested) {
    return (
      <Button variant="outline" disabled>
        Stopping the build
      </Button>
    )
  }
  return (
    <Confirm
      trigger={<Button variant="outline">{running ? "Stop build" : "Cancel deployment"}</Button>}
      title={
        running ? `Stop build ${deployment.number}?` : `Cancel deployment ${deployment.number}?`
      }
      description={
        running
          ? "Its containers are stopped within seconds and nothing is kept."
          : "It leaves the queue. You can queue a new one at any time."
      }
      action={running ? "Stop build" : "Cancel deployment"}
      onConfirm={async () => {
        const result = await cancel.mutateAsync(undefined)
        toast.success(
          result.status === "cancelled"
            ? `Deployment ${deployment.number} cancelled`
            : "Stopping the build",
        )
      }}
    />
  )
}

const TRIGGER: Record<DeploymentDetail["trigger"], string> = {
  manual: "Started from the dashboard",
  redeploy: "Redeploy",
  webhook: "Push to GitHub",
  local: "Local build",
}

/** Where a finished build is served, and what can be done with it. */
export function HostingSection({ deployment }: { deployment: DeploymentDetail }) {
  const hosting = useHosting(deployment.project.slug)
  const liveNumber = hosting.data?.live?.number ?? null
  const live = deployment.is_live
  let state: string
  if (live) state = "Live: visitors to the project's addresses get this deployment."
  else if (deployment.release_status === "pending")
    state = "Its files are being unpacked for serving."
  else if (deployment.release_status === "failed")
    state = `Its files could not be published: ${deployment.release_error ?? "unknown error"}`
  else if (deployment.release_status === "removed")
    state =
      "Its published files were cleaned up. Publish it again to restore them from the artifact."
  else if (deployment.is_published) state = "Published at its own address."
  else state = "Not published. Its files are kept, ready to publish."

  return (
    <Section title="Hosting" description="Every successful build is served at its own address.">
      <Panel>
        <Details
          items={[
            [
              "State",
              <span key="state" className="flex flex-col gap-1">
                <ServeLabel deployment={deployment} />
                {state}
              </span>,
            ],
            [
              "Its address",
              deployment.url ? <SiteAddress key="url" url={deployment.url} /> : "Not served",
            ],
            ...(live && hosting.data
              ? ([["Production", <SiteAddress key="prod" url={hosting.data.production_url} />]] as [
                  string,
                  ReactNode,
                ][])
              : []),
            [
              "Went live",
              deployment.activated_at ? <Time key="live" iso={deployment.activated_at} /> : "Never",
            ],
          ]}
        />
        <div className="border-t px-5 py-3">
          <DeploymentActions deployment={deployment} liveNumber={liveNumber} />
        </div>
      </Panel>
    </Section>
  )
}

function Detail({ deployment }: { deployment: DeploymentDetail }) {
  const { project } = deployment
  const artifact = deployment.artifacts[0]
  return (
    <>
      <PageHeader
        title={
          <span className="flex flex-wrap items-center gap-3">
            {project.name} {deployment.number}
            {project.is_fixture && <FixtureBadge />}
          </span>
        }
        description={
          <span className="flex flex-wrap items-center gap-x-4 gap-y-1">
            <StatusLabel status={deployment.status} className="text-foreground" />
            <ServeLabel deployment={deployment} className="text-sm text-foreground" />
            <Link href={`/projects/${project.slug}`} className="link">
              Open project
            </Link>
          </span>
        }
        actions={
          <>
            <Button variant="outline" asChild>
              <Link href={`/deployments/${deployment.id}/logs`}>
                {isActive(deployment.status) ? "Live logs" : "Build logs"}
              </Link>
            </Button>
            <Actions deployment={deployment} />
          </>
        }
      />
      {!project.is_fixture && <Progress deployment={deployment} />}
      {deployment.status === "queued" && <EngineNotice />}
      {deployment.error_message && (
        <Panel className="border-failure p-5">
          <h2 className="text-base">
            {deployment.status === "cancelled" ? "Why it stopped" : "Why it failed"}
          </h2>
          {deployment.status === "failed" && deployment.failed_step && (
            <p className="mt-1 text-xs text-muted-foreground">
              Stopped in the {STEP_LABEL[deployment.failed_step].toLowerCase()} step
            </p>
          )}
          <p className="mt-1 text-sm">{deployment.error_message}</p>
          <Link
            href={`/deployments/${deployment.id}/logs`}
            className="mt-3 inline-block text-sm link"
          >
            Read the build logs
          </Link>
        </Panel>
      )}
      <Section title="Details">
        <Panel>
          <Details
            items={[
              ["Environment", deployment.environment === "production" ? "Production" : "Preview"],
              ["Started by", TRIGGER[deployment.trigger]],
              ["Branch", <Code key="branch">{deployment.branch}</Code>],
              [
                "Commit",
                deployment.commit_sha ? (
                  <span key="commit">
                    <Code>{deployment.commit_sha}</Code>
                    <span className="block">{deployment.commit_message}</span>
                    {deployment.commit_author && (
                      <span className="block text-muted-foreground">
                        by {deployment.commit_author}
                      </span>
                    )}
                  </span>
                ) : (
                  "Known once the repository is cloned"
                ),
              ],
              ["Created", <Time key="created" iso={deployment.created_at} />],
              [
                "Started",
                deployment.started_at ? (
                  <Time key="s" iso={deployment.started_at} />
                ) : (
                  "Not started"
                ),
              ],
              ["Build time", duration(deployment.duration_seconds)],
              ["Attempt", deployment.attempt > 1 ? `${deployment.attempt} (retried)` : "1"],
              ["Log", plural(deployment.log_line_count, "line")],
            ]}
          />
        </Panel>
      </Section>
      {deployment.status === "ready" && !project.is_fixture && (
        <HostingSection deployment={deployment} />
      )}
      {deployment.build_plan && (
        <Section
          title="Build plan"
          description="What the build ran. Detected values follow the repository; set any of them in the project settings to override it."
        >
          <Plan plan={deployment.build_plan} />
        </Section>
      )}
      <Section
        title="Artifact"
        description="The files the build produced, checked and stored for hosting."
      >
        {artifact ? (
          <Panel>
            <Details
              items={[
                ["Files", plural(artifact.file_count, "file")],
                ["Size", fileSize(artifact.content_bytes)],
                ["Compressed", fileSize(artifact.size_bytes)],
                ["SHA-256", <Code key="sha">{artifact.sha256}</Code>],
                ["Stored", <Time key="stored" iso={artifact.created_at} />],
              ]}
            />
            <div className="border-t px-5 py-3">
              <Button variant="outline" size="sm" asChild>
                <a href={`/api/deployments/${deployment.id}/artifact`} download>
                  <Download aria-hidden="true" />
                  Download .tar.gz
                </a>
              </Button>
            </div>
          </Panel>
        ) : (
          <EmptyState title="No artifact">
            {project.is_fixture
              ? "This is sample data, so no build produced any files."
              : deployment.status === "failed" || deployment.status === "cancelled"
                ? "This build did not finish, so it produced no files."
                : "A finished build lists its files here."}
          </EmptyState>
        )}
      </Section>
    </>
  )
}

export function DeploymentView() {
  const { id } = useParams<{ id: string }>()
  return (
    <QueryView
      loading={<DetailLoading label="Loading the deployment" />}
      query={useDeployment(id)}
      backTo={{ href: "/deployments", label: "All deployments" }}
    >
      {(deployment) => <Detail deployment={deployment} />}
    </QueryView>
  )
}
