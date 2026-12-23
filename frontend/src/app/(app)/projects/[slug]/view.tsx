"use client"

import Link from "next/link"

import { Code, Details } from "@/components/details"
import { BuildTrace, traceSummary } from "@/components/deployments/build-trace"
import { DeploymentTable } from "@/components/deployments/deployment-table"
import { SwitchButton } from "@/components/hosting/deployment-actions"
import { HostingHistory } from "@/components/hosting/history"
import { ProductionPanel } from "@/components/hosting/production-panel"
import { SiteAddress } from "@/components/hosting/site-address"
import { ProjectFrame } from "@/components/projects/project-frame"
import { EmptyState, Panel, QueryView, Section } from "@/components/states"
import { Time } from "@/components/time"
import type { Project } from "@/lib/api"
import { useDeployments, useHosting, usePlatformInfo } from "@/lib/queries"

function Overview({ project }: { project: Project }) {
  const deployments = useDeployments({ project: project.slug, limit: 10 })
  const info = usePlatformInfo()
  const hosting = useHosting(project.slug)
  const framework = info.data?.frameworks.find((item) => item.id === project.framework)
  const { repository } = project
  const liveNumber = hosting.data?.live?.number ?? null

  return (
    <>
      <Section title="Production">
        <ProductionPanel project={project} />
      </Section>

      <Section title="Build history" description={`${traceSummary(project.recent_builds)}.`}>
        {project.recent_builds.length > 0 && (
          <Panel className="space-y-3 p-5">
            <BuildTrace builds={project.recent_builds} interactive className="h-28" />
            <p className="text-xs text-muted-foreground">
              Taller bars took longer to build. Bars below the line are failed builds.
            </p>
          </Panel>
        )}
      </Section>

      <Section
        title="Deployments"
        description="Every successful build keeps its own address. Make any production build live, or roll back to an earlier one."
      >
        <QueryView query={deployments}>
          {({ items, total }) =>
            items.length ? (
              <div className="space-y-3">
                <DeploymentTable
                  deployments={items}
                  showProject={false}
                  actions={(deployment) => (
                    <>
                      {deployment.url && (
                        <a
                          href={deployment.url}
                          target="_blank"
                          rel="noreferrer"
                          className="self-center text-sm link"
                          aria-label={`Visit deployment ${deployment.number}`}
                        >
                          Visit
                        </a>
                      )}
                      <SwitchButton deployment={deployment} liveNumber={liveNumber} size="sm" />
                    </>
                  )}
                />
                {total > items.length && (
                  <Link
                    href={`/deployments?project=${project.slug}`}
                    className="inline-block text-sm link"
                  >
                    Show all {total} deployments
                  </Link>
                )}
              </div>
            ) : (
              <EmptyState title="Never deployed">
                {repository
                  ? "Use New deployment to queue the first one."
                  : "Connect a repository in Settings, then queue the first one."}
              </EmptyState>
            )
          }
        </QueryView>
      </Section>

      {hosting.data && hosting.data.history.length > 0 && (
        <Section title="Production history">
          <HostingHistory events={hosting.data.history} />
        </Section>
      )}

      <Section title="Configuration">
        <Panel>
          <Details
            items={[
              [
                "Address",
                <span key="address">
                  <SiteAddress url={project.production_url} />
                  <span className="block text-xs text-muted-foreground">
                    {project.is_live && !project.is_fixture
                      ? "Serving the live deployment."
                      : "Reserved for this project. Nothing is live here now."}
                  </span>
                </span>,
              ],
              [
                "Repository",
                repository ? (
                  <a
                    key="repository"
                    href={repository.url}
                    target="_blank"
                    rel="noreferrer"
                    className="link"
                  >
                    {repository.url}
                  </a>
                ) : (
                  "Not connected"
                ),
              ],
              ["Default branch", repository ? <Code>{repository.default_branch}</Code> : "None"],
              ["Framework", framework?.name ?? project.framework],
              [
                "Install command",
                project.install_command ? (
                  <Code>{project.install_command}</Code>
                ) : project.framework === "auto" ? (
                  "Detected"
                ) : (
                  "None"
                ),
              ],
              [
                "Build command",
                project.build_command ? (
                  <Code>{project.build_command}</Code>
                ) : project.framework === "auto" ? (
                  "Detected"
                ) : (
                  "None"
                ),
              ],
              [
                "Output folder",
                project.output_directory ? (
                  <Code key="output">{project.output_directory}</Code>
                ) : (
                  "Detected"
                ),
              ],
              ["Automatic publishing", project.auto_publish ? "On" : "Paused"],
              ["Deploy on push", project.auto_deploy ? "On" : "Off"],
              ["Node.js", project.node_version ?? "Detected"],
              ["Created", <Time key="created" iso={project.created_at} />],
            ]}
          />
        </Panel>
      </Section>
    </>
  )
}

export function ProjectView() {
  return <ProjectFrame>{(project) => <Overview project={project} />}</ProjectFrame>
}
