"use client"

import Link from "next/link"
import { useState } from "react"

import { ProjectGrid } from "@/components/projects/project-card"
import { CardsLoading, EmptyState, PageHeader, QueryView } from "@/components/states"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { useProjects } from "@/lib/queries"

export function ProjectsView() {
  const projects = useProjects()
  const [search, setSearch] = useState("")
  const needle = search.trim().toLowerCase()

  return (
    <>
      <PageHeader
        title="Projects"
        actions={
          <Button asChild>
            <Link href="/projects/new">New project</Link>
          </Button>
        }
      />
      <QueryView query={projects} loading={<CardsLoading count={6} />}>
        {(items) => {
          if (items.length === 0) {
            return (
              <EmptyState
                title="No projects yet"
                action={
                  <Button asChild>
                    <Link href="/projects/new">New project</Link>
                  </Button>
                }
              >
                Start with a Git repository that holds a frontend app.
              </EmptyState>
            )
          }
          const matches = items.filter((item) =>
            `${item.name} ${item.repository?.url ?? ""}`.toLowerCase().includes(needle),
          )
          return (
            <div className="space-y-6">
              <Input
                type="search"
                aria-label="Search projects"
                placeholder="Search by name or repository"
                className="max-w-sm"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
              />
              {matches.length ? (
                <>
                  <h2 className="sr-only">Your projects</h2>
                  <ProjectGrid projects={matches} />
                </>
              ) : (
                <EmptyState
                  title={`Nothing matches “${search.trim()}”`}
                  action={
                    <Button variant="outline" onClick={() => setSearch("")}>
                      Clear search
                    </Button>
                  }
                >
                  Check the spelling, or search for part of the repository address.
                </EmptyState>
              )}
            </div>
          )
        }}
      </QueryView>
    </>
  )
}
