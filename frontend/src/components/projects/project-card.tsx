import Link from "next/link"

import { BuildTrace } from "@/components/deployments/build-trace"
import { StatusLabel } from "@/components/deployments/status"
import { FixtureBadge } from "@/components/fixture-badge"
import { Time } from "@/components/time"
import type { Project } from "@/lib/api"
import { repositoryName } from "@/lib/format"
import { cn } from "@/lib/utils"

export function ProjectCard({ project }: { project: Project }) {
  const latest = project.recent_builds[0]
  return (
    <article className="relative flex flex-col gap-5 rounded-lg border bg-surface p-5 transition-colors hover:border-input">
      <div className="space-y-1">
        <div className="flex items-start justify-between gap-3">
          <h3 className="min-w-0 truncate text-base">
            {/* The link covers the whole card. */}
            <Link
              href={`/projects/${project.slug}`}
              className="after:absolute after:inset-0 after:rounded-lg"
            >
              {project.name}
            </Link>
          </h3>
          {project.is_fixture && <FixtureBadge />}
        </div>
        <p className="truncate text-sm text-muted-foreground">
          {project.repository ? repositoryName(project.repository.url) : "No repository connected"}
        </p>
        {!project.is_fixture && (
          <p className="flex min-w-0 items-center gap-2 pt-1 text-xs">
            <span
              className={cn(
                "size-2 shrink-0 rounded-full",
                project.is_live ? "bg-success" : "bg-muted-foreground/40",
              )}
              aria-hidden="true"
            />
            {project.is_live ? (
              // Above the card's own link, so the address opens the site.
              <a
                href={project.production_http_url}
                target="_blank"
                rel="noreferrer"
                className="relative z-10 truncate font-mono link"
              >
                {new URL(project.production_http_url).host}
              </a>
            ) : (
              <span className="text-muted-foreground">Not live</span>
            )}
          </p>
        )}
      </div>
      <BuildTrace builds={project.recent_builds} />
      <div className="flex items-center justify-between gap-3 text-sm text-muted-foreground">
        {latest ? (
          <>
            <StatusLabel status={latest.status} className="text-foreground" />
            <Time iso={latest.created_at} />
          </>
        ) : (
          <span>Never deployed</span>
        )}
      </div>
    </article>
  )
}

export function ProjectGrid({ projects }: { projects: Project[] }) {
  return (
    <ul className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
      {projects.map((project) => (
        <li key={project.id}>
          <ProjectCard project={project} />
        </li>
      ))}
    </ul>
  )
}
