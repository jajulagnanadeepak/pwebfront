"use client"

import { Download } from "lucide-react"
import Link from "next/link"
import { useParams } from "next/navigation"
import { useEffect, useRef, useState } from "react"

import { STEP_LABEL, StatusLabel } from "@/components/deployments/status"
import { FixtureBadge } from "@/components/fixture-badge"
import { SimpleSelect } from "@/components/forms/simple-select"
import { EmptyState, PageHeader, Panel, QueryView } from "@/components/states"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import type { BuildStep, DeploymentDetail, LogLine } from "@/lib/api"
import { duration, plural } from "@/lib/format"
import { type LogStreamState, useLogStream } from "@/lib/log-stream"
import { useDeployment } from "@/lib/queries"
import { cn } from "@/lib/utils"

const clock = (iso: string) => new Date(iso).toLocaleTimeString("en", { hour12: false })

const WARNING = /\b(warn(ing)?|deprecated)\b/i
/** Lines rendered at once. Earlier ones are a click away, and the download has them all. */
export const LOG_PAGE = 1000

/** How a line should look: errors and warnings stand out without relying on color alone. */
export function lineKind(line: LogLine): "error" | "warning" | "system" | "output" {
  if (line.stream === "stderr" && !WARNING.test(line.message)) return "error"
  if (line.message.startsWith("Error:") && line.stream === "system") return "error"
  if (WARNING.test(line.message)) return "warning"
  return line.stream === "system" ? "system" : "output"
}

function Lines({ lines, follow }: { lines: LogLine[]; follow: boolean }) {
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (follow && box.current) box.current.scrollTop = box.current.scrollHeight
  }, [lines, follow])
  return (
    <Panel className="overflow-hidden">
      <div
        ref={box}
        role="log"
        aria-label="Build log"
        aria-live="off"
        tabIndex={0}
        className="max-h-[65dvh] overflow-auto py-3 font-mono text-xs leading-6"
      >
        {lines.map((line) => {
          const kind = lineKind(line)
          return (
            <div
              key={line.sequence}
              className={cn(
                "grid w-max min-w-full grid-cols-[4.5rem_4.5rem_1fr] gap-3 border-l-2 border-transparent px-4",
                kind === "error" && "border-failure bg-failure/10",
                kind === "warning" && "border-warning bg-warning/10",
                kind === "system" && "text-muted-foreground",
              )}
            >
              <span className="text-muted-foreground select-none">{clock(line.created_at)}</span>
              <span className="text-muted-foreground select-none">
                {line.step ? STEP_LABEL[line.step] : ""}
              </span>
              <span className="whitespace-pre">
                {kind === "error" && <span className="sr-only">Error output: </span>}
                {kind === "warning" && <span className="sr-only">Warning: </span>}
                {line.message}
              </span>
            </div>
          )
        })}
      </div>
    </Panel>
  )
}

function connectionText(stream: LogStreamState): string {
  if (stream.connection === "connecting") return "Connecting to the log"
  if (stream.connection === "reconnecting") return "Connection lost, reconnecting"
  if (stream.connection === "live") return "Live"
  return stream.durationSeconds !== null
    ? `Finished in ${duration(stream.durationSeconds)}`
    : "Finished"
}

function Logs({ deployment }: { deployment: DeploymentDetail }) {
  const stream = useLogStream(deployment.id)
  const [search, setSearch] = useState("")
  const [step, setStep] = useState<"all" | BuildStep>("all")
  const [follow, setFollow] = useState(true)
  const [pages, setPages] = useState(1)
  const needle = search.trim().toLowerCase()
  const status = stream.status ?? deployment.status
  const steps = [...new Set(stream.lines.map((line) => line.step).filter(Boolean))] as BuildStep[]

  const shown = stream.lines.filter(
    (line) =>
      (step === "all" || line.step === step) &&
      (!needle || line.message.toLowerCase().includes(needle)),
  )
  const limit = pages * LOG_PAGE
  const visible = shown.length > limit ? shown.slice(-limit) : shown
  const hidden = shown.length - visible.length

  return (
    <>
      <PageHeader
        title={
          <span className="flex flex-wrap items-center gap-3">
            Build logs
            {deployment.project.is_fixture && <FixtureBadge />}
          </span>
        }
        description={
          <span className="flex flex-wrap items-center gap-x-4 gap-y-1">
            <StatusLabel status={status} className="text-foreground" />
            <Link href={`/deployments/${deployment.id}`} className="link">
              {deployment.project.name} {deployment.number}
            </Link>
            <span role="status">{connectionText(stream)}</span>
          </span>
        }
        actions={
          stream.lines.length > 0 && (
            <Button variant="outline" asChild>
              <a href={`/api/deployments/${deployment.id}/logs.txt`} download>
                <Download aria-hidden="true" />
                Download log
              </a>
            </Button>
          )
        }
      />
      {stream.errorMessage && (
        <Panel className="border-failure p-4 text-sm">{stream.errorMessage}</Panel>
      )}
      {stream.lines.length === 0 ? (
        <EmptyState title={stream.connection === "ended" ? "No log lines" : "Waiting for output"}>
          {status === "queued"
            ? "The log starts when a worker picks up this deployment."
            : stream.connection === "ended"
              ? "This deployment never started a build."
              : "Lines appear here as the build writes them."}
        </EmptyState>
      ) : (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-3">
              <Input
                type="search"
                aria-label="Search the log"
                placeholder="Search the log"
                className="max-w-xs"
                value={search}
                onChange={(event) => {
                  setSearch(event.target.value)
                  setPages(1)
                }}
              />
              <SimpleSelect
                aria-label="Step"
                className="w-36"
                value={step}
                onChange={(value) => {
                  setStep(value as "all" | BuildStep)
                  setPages(1)
                }}
                options={[
                  { value: "all", label: "All steps" },
                  ...steps.map((value) => ({ value, label: STEP_LABEL[value] })),
                ]}
              />
              <label className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={follow}
                  onChange={(event) => setFollow(event.target.checked)}
                />
                Follow new lines
              </label>
            </div>
            <p className="text-sm text-muted-foreground">
              {shown.length === stream.lines.length
                ? plural(stream.lines.length, "line")
                : `${plural(shown.length, "match", "matches")} in ${plural(stream.lines.length, "line")}`}
            </p>
          </div>
          {hidden > 0 && (
            <Panel className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 text-sm">
              <p className="text-muted-foreground">
                {plural(hidden, "earlier line")} not shown, to keep this page fast. The download has
                every line.
              </p>
              <Button variant="outline" size="sm" onClick={() => setPages(pages + 1)}>
                Show {Math.min(LOG_PAGE, hidden).toLocaleString("en")} earlier lines
              </Button>
            </Panel>
          )}
          {visible.length > 0 && <Lines lines={visible} follow={follow && !needle} />}
        </div>
      )}
    </>
  )
}

export function LogsView() {
  const { id } = useParams<{ id: string }>()
  return (
    <QueryView
      query={useDeployment(id)}
      backTo={{ href: "/deployments", label: "All deployments" }}
    >
      {(deployment) => <Logs deployment={deployment} />}
    </QueryView>
  )
}
