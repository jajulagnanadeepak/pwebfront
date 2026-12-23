"use client"

import { Rocket } from "lucide-react"
import Link from "next/link"
import { useParams, usePathname } from "next/navigation"
import type { ReactNode } from "react"

import { NewDeploymentDialog } from "@/components/deployments/new-deployment-dialog"
import { FixtureBadge } from "@/components/fixture-badge"
import { DetailLoading, PageHeader, QueryView } from "@/components/states"
import { Button } from "@/components/ui/button"
import type { Project } from "@/lib/api"
import { useProject } from "@/lib/queries"
import { cn } from "@/lib/utils"

const TABS = [
  ["", "Overview"],
  ["/variables", "Environment variables"],
  ["/domains", "Domains"],
  ["/settings", "Settings"],
] as const

/** Header and section links that every page of a project shares. */
export function ProjectFrame({ children }: { children: (project: Project) => ReactNode }) {
  const { slug } = useParams<{ slug: string }>()
  const pathname = usePathname()
  const query = useProject(slug)

  return (
    <QueryView
      query={query}
      loading={<DetailLoading label="Loading the project" />}
      backTo={{ href: "/projects", label: "All projects" }}
    >
      {(project) => {
        const base = `/projects/${project.slug}`
        return (
          <>
            <div className="space-y-6">
              <PageHeader
                title={
                  <span className="flex flex-wrap items-center gap-3">
                    {project.name}
                    {project.is_fixture && <FixtureBadge />}
                  </span>
                }
                actions={
                  <NewDeploymentDialog projects={[project]}>
                    <Button>
                      <Rocket aria-hidden="true" />
                      New deployment
                    </Button>
                  </NewDeploymentDialog>
                }
              />
              <nav aria-label="Project" className="overflow-x-auto border-b">
                <ul className="flex gap-6">
                  {TABS.map(([path, label]) => {
                    const active = pathname === base + path
                    return (
                      <li key={path}>
                        <Link
                          href={base + path}
                          aria-current={active ? "page" : undefined}
                          className={cn(
                            "-mb-px block border-b-2 py-2.5 text-sm whitespace-nowrap -outline-offset-2",
                            active
                              ? "border-link font-medium"
                              : "border-transparent text-muted-foreground hover:text-foreground",
                          )}
                        >
                          {label}
                        </Link>
                      </li>
                    )
                  })}
                </ul>
              </nav>
            </div>
            {children(project)}
          </>
        )
      }}
    </QueryView>
  )
}
