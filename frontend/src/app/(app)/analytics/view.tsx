"use client"

import Link from "next/link"
import { useState } from "react"

import { DailyChart } from "@/components/daily-chart"
import { FixtureBadge } from "@/components/fixture-badge"
import { SimpleSelect } from "@/components/forms/simple-select"
import { EmptyState, PageHeader, Panel, QueryView, Section } from "@/components/states"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import type { Analytics } from "@/lib/api"
import { duration } from "@/lib/format"
import { useAnalytics } from "@/lib/queries"

const percent = (value: number) => `${Math.round(value * 100)}%`

function Results({ data }: { data: Analytics }) {
  const finished = data.succeeded + data.failed
  if (finished === 0) {
    return (
      <EmptyState title={`No finished builds in the last ${data.days} days`}>
        Success rate, build times and daily results appear once builds finish. Queued and cancelled
        deployments do not count.
      </EmptyState>
    )
  }
  const facts = [
    ["Success rate", percent(data.success_rate ?? 0)],
    ["Finished builds", String(finished)],
    ["Median build time", duration(data.median_seconds)],
  ]
  return (
    <>
      <dl className="flex flex-wrap gap-x-14 gap-y-6">
        {facts.map(([label, value]) => (
          <div key={label} className="flex flex-col-reverse gap-1">
            <dt className="text-sm text-muted-foreground">{label}</dt>
            <dd className="text-3xl font-semibold">{value}</dd>
          </div>
        ))}
      </dl>
      <Section title="Builds per day" description="Days are in UTC.">
        <Panel className="p-5">
          <DailyChart daily={data.daily} />
        </Panel>
      </Section>
      <Section title="By project">
        <Panel className="overflow-hidden">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="pl-4">Project</TableHead>
                <TableHead className="text-right">Succeeded</TableHead>
                <TableHead className="text-right">Failed</TableHead>
                <TableHead className="text-right">Success rate</TableHead>
                <TableHead className="pr-4 text-right">Median build time</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.projects.map((row) => (
                <TableRow key={row.project.id} className="tabular-nums">
                  <TableCell className="pl-4">
                    <span className="flex items-center gap-2">
                      <Link href={`/projects/${row.project.slug}`} className="link">
                        {row.project.name}
                      </Link>
                      {row.project.is_fixture && <FixtureBadge />}
                    </span>
                  </TableCell>
                  <TableCell className="text-right">{row.succeeded}</TableCell>
                  <TableCell className="text-right">{row.failed}</TableCell>
                  <TableCell className="text-right">
                    {percent(row.succeeded / (row.succeeded + row.failed))}
                  </TableCell>
                  <TableCell className="pr-4 text-right">{duration(row.median_seconds)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Panel>
      </Section>
    </>
  )
}

export function AnalyticsView() {
  const [days, setDays] = useState("30")
  const analytics = useAnalytics(days)
  return (
    <>
      <PageHeader
        title="Analytics"
        description="How your builds are doing. Visitor numbers are not collected yet."
        actions={
          <SimpleSelect
            aria-label="Period"
            className="w-40"
            value={days}
            onChange={setDays}
            options={[
              { value: "7", label: "Last 7 days" },
              { value: "30", label: "Last 30 days" },
              { value: "90", label: "Last 90 days" },
            ]}
          />
        }
      />
      <QueryView query={analytics}>{(data) => <Results data={data} />}</QueryView>
    </>
  )
}
