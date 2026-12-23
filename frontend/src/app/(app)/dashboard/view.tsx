"use client"

import { Rocket } from "lucide-react"
import Link from "next/link"

import { DeploymentTable } from "@/components/deployments/deployment-table"
import { EngineNotice } from "@/components/deployments/engine-notice"
import { NewDeploymentDialog } from "@/components/deployments/new-deployment-dialog"
import { ProjectGrid } from "@/components/projects/project-card"
import {
  CardsLoading,
  EmptyState,
  OverviewLoading,
  PageHeader,
  Panel,
  QueryView,
  Section,
} from "@/components/states"
import { Time } from "@/components/time"
import { Button } from "@/components/ui/button"
import type { Activity, Dashboard } from "@/lib/api"
import { plural } from "@/lib/format"
import { useDashboard, useProjects } from "@/lib/queries"

function Stats({ stats }: { stats: Dashboard["stats"] }) {
  const items = [
    ["Projects", stats.total_projects],
    ["Running websites", stats.running_websites],
    ["Successful deployments", stats.successful_deployments],
    ["Failed deployments", stats.failed_deployments],
  ] as const
  return (
    <div className="space-y-3">
      <dl className="grid grid-cols-2 gap-px overflow-hidden rounded-lg border bg-border lg:grid-cols-4">
        {items.map(([label, value]) => (
          <div key={label} className="flex flex-col-reverse justify-end gap-1 bg-surface p-5">
            <dt className="text-sm text-muted-foreground">{label}</dt>
            <dd className="text-3xl font-semibold tabular-nums">{value}</dd>
          </div>
        ))}
      </dl>
      {stats.fixture_projects > 0 && (
        <p className="text-sm text-muted-foreground">
          These numbers include {plural(stats.fixture_projects, "sample project")} from the
          development seed command. Sample websites are not really running.
        </p>
      )}
    </div>
  )
}

function ActivityList({ activity }: { activity: Activity[] }) {
  return (
    <Panel>
      <ol className="divide-y">
        {activity.map((event) => (
          <li
            key={event.id}
            className="flex items-baseline justify-between gap-4 px-4 py-3 text-sm"
          >
            <span className="min-w-0 break-words">{event.summary}</span>
            <Time iso={event.created_at} className="shrink-0 text-xs text-muted-foreground" />
          </li>
        ))}
      </ol>
    </Panel>
  )
}

export function DashboardView() {
  const dashboard = useDashboard()
  const projects = useProjects()

  return (
    <>
      <PageHeader
        title="Overview"
        actions={
          <>
            <Button variant="outline" asChild>
              <Link href="/projects/new">New project</Link>
            </Button>
            <NewDeploymentDialog projects={projects.data ?? []}>
              <Button disabled={!projects.data}>
                <Rocket aria-hidden="true" />
                New deployment
              </Button>
            </NewDeploymentDialog>
          </>
        }
      />
      <QueryView query={dashboard} loading={<OverviewLoading />}>
        {(data) =>
          data.stats.total_projects === 0 ? (
            <EmptyState
              title="Create your first project"
              action={
                <Button asChild>
                  <Link href="/projects/new">New project</Link>
                </Button>
              }
            >
              A project links a Git repository to its build settings, variables and domains. Your
              deployments and results will appear here.
            </EmptyState>
          ) : (
            <>
              <EngineNotice />
              <Stats stats={data.stats} />
              <Section
                title="Projects"
                actions={
                  <Link href="/projects" className="text-sm link">
                    All projects
                  </Link>
                }
              >
                <QueryView query={projects} loading={<CardsLoading />}>
                  {(items) => <ProjectGrid projects={items.slice(0, 6)} />}
                </QueryView>
              </Section>
              <Section
                title="Recent deployments"
                actions={
                  <Link href="/deployments" className="text-sm link">
                    All deployments
                  </Link>
                }
              >
                {data.recent_deployments.length ? (
                  <DeploymentTable deployments={data.recent_deployments} />
                ) : (
                  <EmptyState title="No deployments yet">
                    Queue one from any project that has a repository.
                  </EmptyState>
                )}
              </Section>
              <Section title="Your latest activity">
                <ActivityList activity={data.activity} />
              </Section>
            </>
          )
        }
      </QueryView>
    </>
  )
}
