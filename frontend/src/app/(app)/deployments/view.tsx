"use client"

import { usePathname, useRouter, useSearchParams } from "next/navigation"

import { DeploymentTable } from "@/components/deployments/deployment-table"
import { STATUS } from "@/components/deployments/status"
import { ENVIRONMENTS, SimpleSelect } from "@/components/forms/simple-select"
import { EmptyState, PageHeader, QueryView } from "@/components/states"
import { Button } from "@/components/ui/button"
import { useDeployments, useProjects } from "@/lib/queries"

const PAGE_SIZE = 25
const ALL = "all"

export function DeploymentsView() {
  const router = useRouter()
  const pathname = usePathname()
  const params = useSearchParams()
  const projects = useProjects()

  const project = params.get("project") ?? ""
  const status = params.get("status") ?? ""
  const environment = params.get("environment") ?? ""
  const page = Math.max(1, Math.trunc(Number(params.get("page"))) || 1)
  const query = useDeployments({
    project,
    status,
    environment,
    limit: PAGE_SIZE,
    offset: (page - 1) * PAGE_SIZE,
  })

  /** Filters live in the URL, so a filtered list can be bookmarked. */
  function set(name: string, value: string) {
    const next = new URLSearchParams(params)
    if (value && value !== ALL) next.set(name, value)
    else next.delete(name)
    if (name !== "page") next.delete("page")
    const search = next.toString()
    router.replace(search ? `${pathname}?${search}` : pathname, { scroll: false })
  }

  const filtered = Boolean(project || status || environment)
  return (
    <>
      <PageHeader
        title="Deployments"
        description="Every deployment of your projects, newest first."
      />
      <div className="space-y-6">
        <div className="grid gap-3 sm:max-w-2xl sm:grid-cols-3">
          <SimpleSelect
            aria-label="Project"
            value={project || ALL}
            onChange={(value) => set("project", value)}
            options={[
              { value: ALL, label: "All projects" },
              ...(projects.data ?? []).map((item) => ({ value: item.slug, label: item.name })),
            ]}
          />
          <SimpleSelect
            aria-label="Status"
            value={status || ALL}
            onChange={(value) => set("status", value)}
            options={[
              { value: ALL, label: "Any status" },
              ...Object.entries(STATUS).map(([value, { label }]) => ({ value, label })),
            ]}
          />
          <SimpleSelect
            aria-label="Environment"
            value={environment || ALL}
            onChange={(value) => set("environment", value)}
            options={[{ value: ALL, label: "Any environment" }, ...ENVIRONMENTS]}
          />
        </div>
        <QueryView query={query}>
          {({ items, total }) => {
            if (items.length === 0) {
              return filtered || page > 1 ? (
                <EmptyState
                  title="No deployments match"
                  action={
                    <Button variant="outline" onClick={() => router.replace(pathname)}>
                      Clear filters
                    </Button>
                  }
                >
                  Try another project, status or environment.
                </EmptyState>
              ) : (
                <EmptyState title="No deployments yet">
                  Open a project and use New deployment to queue the first one.
                </EmptyState>
              )
            }
            const first = (page - 1) * PAGE_SIZE + 1
            return (
              <div className="space-y-4">
                <DeploymentTable deployments={items} />
                <div className="flex items-center justify-between gap-4">
                  <p className="text-sm text-muted-foreground">
                    {first} to {first + items.length - 1} of {total}
                  </p>
                  {total > PAGE_SIZE && (
                    <div className="flex gap-2">
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={page === 1}
                        onClick={() => set("page", String(page - 1))}
                      >
                        Newer
                      </Button>
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={page * PAGE_SIZE >= total}
                        onClick={() => set("page", String(page + 1))}
                      >
                        Older
                      </Button>
                    </div>
                  )}
                </div>
              </div>
            )
          }}
        </QueryView>
      </div>
    </>
  )
}
