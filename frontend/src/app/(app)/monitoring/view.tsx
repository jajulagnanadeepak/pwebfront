"use client"

import { CircleCheck, CircleX, TriangleAlert } from "lucide-react"
import Link from "next/link"
import { useState } from "react"

import { STEP_LABEL } from "@/components/deployments/status"
import { DailyChart } from "@/components/daily-chart"
import { Details } from "@/components/details"
import { SimpleSelect } from "@/components/forms/simple-select"
import { EmptyState, PageHeader, Panel, QueryView, Section } from "@/components/states"
import { Time } from "@/components/time"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import type {
  BuildMetrics,
  CheckStatus,
  Container,
  Health,
  HostReport,
  Monitoring,
  MonitoringWindow,
  Storage,
} from "@/lib/api"
import { fileSize, percent, plural, seconds } from "@/lib/format"
import { useMe, useMonitoring } from "@/lib/queries"
import { cn } from "@/lib/utils"

const CHECK_LABEL: Record<string, string> = {
  database: "Database",
  migrations: "Schema",
  build_worker: "Build worker",
  hosting_agent: "Hosting agent",
  build_queue: "Build queue",
  containers: "Containers",
  gateway: "Gateway",
  sites: "Site server",
}

const OVERALL: Record<Health["status"], { label: string; text: string }> = {
  ok: { label: "Everything is working", text: "text-success" },
  degraded: { label: "Some parts need attention", text: "text-warning" },
  down: { label: "The platform cannot work", text: "text-failure" },
}

export function StatusIcon({ status, className }: { status: CheckStatus; className?: string }) {
  const Icon = status === "ok" ? CircleCheck : status === "warning" ? TriangleAlert : CircleX
  const color =
    status === "ok" ? "text-success" : status === "warning" ? "text-warning" : "text-failure"
  return <Icon className={cn("size-4 shrink-0", color, className)} aria-hidden="true" />
}

function HealthPanel({ health }: { health: Health }) {
  const overall = OVERALL[health.status]
  return (
    <div className="space-y-3">
      <p className={cn("flex items-center gap-2 font-medium", overall.text)} role="status">
        <StatusIcon
          status={health.status === "ok" ? "ok" : health.status === "down" ? "error" : "warning"}
        />
        {overall.label}
        <span className="text-sm font-normal text-muted-foreground">
          · checked <Time iso={health.checked_at} />
        </span>
      </p>
      <ul className="grid gap-px overflow-hidden rounded-lg border bg-border sm:grid-cols-2 xl:grid-cols-4">
        {health.checks.map((check) => (
          <li key={check.name} className="flex gap-3 bg-surface p-4">
            <StatusIcon status={check.status} className="mt-0.5" />
            <div className="min-w-0 space-y-0.5">
              <p className="text-sm font-medium">
                {CHECK_LABEL[check.name] ?? check.name}
                <span className="sr-only">: {check.status}</span>
              </p>
              {check.detail && (
                <p className="text-xs break-words text-muted-foreground">{check.detail}</p>
              )}
              {check.latency_ms !== null && (
                <p className="text-xs text-muted-foreground tabular-nums">{check.latency_ms} ms</p>
              )}
            </div>
          </li>
        ))}
      </ul>
    </div>
  )
}

function Stat({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <div className="flex flex-col-reverse justify-end gap-1 bg-surface p-5">
      <dt className="text-sm text-muted-foreground">
        {label}
        {note && <span className="block text-xs">{note}</span>}
      </dt>
      <dd className="text-2xl font-semibold tabular-nums">{value}</dd>
    </div>
  )
}

const hour = (iso: string) =>
  new Date(iso).toLocaleString("en", {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  })
const day = (iso: string) =>
  new Date(iso).toLocaleDateString("en", { month: "short", day: "numeric", timeZone: "UTC" })

function Builds({ builds }: { builds: BuildMetrics }) {
  const hourly = builds.window_hours <= 48
  const maxFailures = Math.max(1, ...builds.failures_by_step.map((item) => item.count))
  return (
    <div className="space-y-6">
      <dl className="grid grid-cols-2 gap-px overflow-hidden rounded-lg border bg-border lg:grid-cols-4">
        <Stat
          label="Finished builds"
          value={String(builds.finished)}
          note={`${builds.succeeded} ready, ${builds.failed} failed, ${builds.cancelled} cancelled`}
        />
        <Stat
          label="Success rate"
          value={percent(builds.success_rate)}
          note="Ready out of ready and failed"
        />
        <Stat
          label="Build time"
          value={seconds(builds.duration_p50)}
          note={`Median; 95% within ${seconds(builds.duration_p95)}`}
        />
        <Stat
          label="Wait in queue"
          value={seconds(builds.queue_wait_p50)}
          note={`Median; 95% within ${seconds(builds.queue_wait_p95)}`}
        />
      </dl>
      <p className="text-sm text-muted-foreground">
        Now: {plural(builds.active, "build")} running, {plural(builds.queued, "deployment")}{" "}
        waiting.
        {builds.duration_max !== null &&
          ` Longest build in this window: ${seconds(builds.duration_max)}.`}
      </p>
      {builds.finished > 0 && (
        <Panel className="p-5">
          <DailyChart
            daily={builds.series.map((period) => ({
              day: period.start,
              succeeded: period.succeeded,
              failed: period.failed,
            }))}
            format={hourly ? hour : day}
            unit={hourly ? "Hour" : "Day"}
          />
        </Panel>
      )}
      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,2fr)]">
        <div className="space-y-3">
          <h3 className="text-sm font-medium">Failures by step</h3>
          {builds.failures_by_step.length === 0 ? (
            <p className="text-sm text-muted-foreground">No failed builds in this window.</p>
          ) : (
            <ul className="space-y-2">
              {builds.failures_by_step.map((item) => (
                <li
                  key={item.step ?? "unknown"}
                  className="grid grid-cols-[6rem_minmax(0,1fr)_2rem] items-center gap-3 text-sm"
                >
                  <span>{item.step ? STEP_LABEL[item.step] : "Unknown"}</span>
                  <span className="h-2 overflow-hidden rounded-full bg-muted" aria-hidden="true">
                    <span
                      className="block h-full rounded-full bg-failure"
                      style={{ width: `${(item.count / maxFailures) * 100}%` }}
                    />
                  </span>
                  <span className="text-right tabular-nums">{item.count}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
        <div className="space-y-3">
          <h3 className="text-sm font-medium">Recent failures</h3>
          {builds.recent_failures.length === 0 ? (
            <p className="text-sm text-muted-foreground">None.</p>
          ) : (
            <Panel>
              <ul className="divide-y">
                {builds.recent_failures.map((failure) => (
                  <li key={failure.id} className="space-y-1 px-4 py-3 text-sm">
                    <p className="flex flex-wrap items-baseline justify-between gap-x-4">
                      <Link href={`/deployments/${failure.id}`} className="font-medium link">
                        {failure.project.name} {failure.number}
                      </Link>
                      <span className="text-xs text-muted-foreground">
                        {failure.failed_step ? `${STEP_LABEL[failure.failed_step]} · ` : ""}
                        {failure.finished_at && <Time iso={failure.finished_at} />}
                      </span>
                    </p>
                    <p className="break-words text-muted-foreground">
                      {failure.error_message ?? "No message"}
                    </p>
                  </li>
                ))}
              </ul>
            </Panel>
          )}
        </div>
      </div>
    </div>
  )
}

function MemoryBar({ container }: { container: Container }) {
  const { memory_bytes: used, memory_limit_bytes: limit } = container
  if (used === null) return <span className="text-muted-foreground">—</span>
  const share = limit ? Math.min(1, used / limit) : null
  return (
    <span className="flex min-w-40 items-center gap-2">
      <span className="tabular-nums">{fileSize(used)}</span>
      {share !== null && (
        <>
          <span className="h-1.5 w-16 overflow-hidden rounded-full bg-muted" aria-hidden="true">
            <span
              className={cn(
                "block h-full rounded-full",
                share > 0.85 ? "bg-failure" : "bg-success",
              )}
              style={{ width: `${share * 100}%` }}
            />
          </span>
          <span className="text-xs text-muted-foreground">of {fileSize(limit!)}</span>
        </>
      )}
    </span>
  )
}

function containerStatus(container: Container): CheckStatus {
  if (container.health === "unhealthy") return "error"
  if (container.state === "running") return container.health === "starting" ? "warning" : "ok"
  return container.service === "migrate" && container.status?.startsWith("Exited (0)")
    ? "ok"
    : "error"
}

function Host({ host }: { host: HostReport | null }) {
  if (host === null) {
    return (
      <EmptyState title="No container report yet">
        The build worker reports the Docker host every half minute. It needs Docker, so this stays
        empty while no worker runs.
      </EmptyState>
    )
  }
  const engine = host.engine
  return (
    <div className="space-y-4">
      <p className="text-sm text-muted-foreground">
        Docker {engine.version ?? "?"} on {engine.os ?? "an unknown system"}, {engine.cpus ?? "?"}{" "}
        CPUs, {typeof engine.memory_bytes === "number" ? fileSize(engine.memory_bytes) : "?"}{" "}
        memory. {plural(host.build_containers, "build container")} running. Reported{" "}
        <Time iso={host.reported_at} /> by the worker.
      </p>
      {host.containers.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          The worker does not run under Docker Compose, so platform containers are not listed.
        </p>
      ) : (
        <Panel className="overflow-x-auto">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="pl-4">Service</TableHead>
                <TableHead>State</TableHead>
                <TableHead className="text-right">CPU</TableHead>
                <TableHead>Memory</TableHead>
                <TableHead className="pr-4 text-right">Processes</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {host.containers.map((container) => (
                <TableRow key={container.name ?? container.service}>
                  <TableCell className="py-3 pl-4">
                    <span className="font-medium">{container.service ?? container.name}</span>
                    <span className="block font-mono text-xs text-muted-foreground">
                      {container.image}
                    </span>
                  </TableCell>
                  <TableCell>
                    <span className="flex items-center gap-2 text-sm">
                      <StatusIcon status={containerStatus(container)} />
                      {container.status ?? container.state}
                    </span>
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    {container.cpu_percent === null ? "—" : `${container.cpu_percent.toFixed(1)}%`}
                  </TableCell>
                  <TableCell>
                    <MemoryBar container={container} />
                  </TableCell>
                  <TableCell className="pr-4 text-right tabular-nums">
                    {container.pids ?? "—"}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Panel>
      )}
    </div>
  )
}

function StoragePanel({ storage }: { storage: Storage }) {
  return (
    <Panel>
      <Details
        items={[
          [
            "Build archives",
            `${plural(storage.artifacts, "archive")}, ${fileSize(storage.artifact_bytes)} (${fileSize(storage.content_bytes)} unpacked)`,
          ],
          ["Releases on disk", plural(storage.releases_available, "release")],
          ["Live sites", plural(storage.live_sites, "project")],
          ["Database", fileSize(storage.database_bytes)],
          ["Build log lines", `About ${storage.log_lines.toLocaleString("en")}`],
          ["Signed-in sessions", String(storage.open_sessions)],
        ]}
      />
    </Panel>
  )
}

function Services({ data }: { data: Monitoring }) {
  return (
    <Panel>
      <Details
        items={[
          [
            "Build workers",
            data.workers.length
              ? data.workers.map((worker) => (
                  <span key={worker.id} className="block">
                    <code className="font-mono text-xs">{worker.id}</code>: {worker.running} of{" "}
                    {worker.concurrency} running, seen <Time iso={worker.last_seen_at} />
                  </span>
                ))
              : "None running",
          ],
          [
            "Hosting agents",
            data.hosting_agents.length
              ? data.hosting_agents.map((agent) => (
                  <span key={agent.id} className="block">
                    <code className="font-mono text-xs">{agent.id}</code>: {agent.routes} addresses,{" "}
                    {agent.releases} releases, seen <Time iso={agent.last_seen_at} />
                    {agent.last_error && (
                      <span className="block text-xs text-failure">{agent.last_error}</span>
                    )}
                  </span>
                ))
              : "None running",
          ],
        ]}
      />
    </Panel>
  )
}

function Routes({ routes }: { routes: Monitoring["routes"] }) {
  if (routes.length === 0) return <p className="text-sm text-muted-foreground">No requests yet.</p>
  return (
    <Panel className="overflow-x-auto">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead className="pl-4">Route</TableHead>
            <TableHead className="text-right">Requests</TableHead>
            <TableHead className="pr-4 text-right">Mean time to first byte</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {routes.map((route) => (
            <TableRow key={route.route}>
              <TableCell className="py-2 pl-4 font-mono text-xs">{route.route}</TableCell>
              <TableCell className="text-right tabular-nums">{route.requests}</TableCell>
              <TableCell className="pr-4 text-right tabular-nums">{route.mean_ms} ms</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Panel>
  )
}

function Dashboard() {
  const [window, setWindow] = useState<MonitoringWindow>("24h")
  const query = useMonitoring(window)
  return (
    <>
      <PageHeader
        title="Monitoring"
        description="Health of every part of the platform, build results and the containers it runs. Refreshes every 15 seconds."
        actions={
          <SimpleSelect
            aria-label="Period"
            className="w-44"
            value={window}
            onChange={(value) => setWindow(value as MonitoringWindow)}
            options={[
              { value: "24h", label: "Last 24 hours" },
              { value: "7d", label: "Last 7 days" },
              { value: "30d", label: "Last 30 days" },
            ]}
          />
        }
      />
      <QueryView query={query}>
        {(data) => (
          <>
            <Section title="Health">
              <HealthPanel health={data.health} />
            </Section>
            <Section title="Builds" description="Every project on the platform, not only yours.">
              <Builds builds={data.builds} />
            </Section>
            <Section
              title="Containers"
              description="The platform's services, as Docker reports them."
            >
              <Host host={data.host} />
            </Section>
            <div className="grid gap-10 xl:grid-cols-2">
              <Section title="Background services">
                <Services data={data} />
              </Section>
              <Section title="Storage">
                <StoragePanel storage={data.storage} />
              </Section>
            </div>
            <Section
              title="API requests"
              description="The busiest routes since the API last started. /api/metrics has the full set for Prometheus."
            >
              <Routes routes={data.routes} />
            </Section>
          </>
        )}
      </QueryView>
    </>
  )
}

export function MonitoringView() {
  const me = useMe()
  return (
    <QueryView query={me}>
      {(user) =>
        user.role === "admin" ? (
          <Dashboard />
        ) : (
          <>
            <PageHeader title="Monitoring" />
            <EmptyState title="Only administrators can open this">
              Monitoring covers every project on the platform.
            </EmptyState>
          </>
        )
      }
    </QueryView>
  )
}
