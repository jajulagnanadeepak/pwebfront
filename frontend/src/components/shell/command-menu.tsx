"use client"

import { CornerDownLeft, Search } from "lucide-react"
import { useRouter } from "next/navigation"
import { useTheme } from "next-themes"
import { useEffect, useId, useMemo, useState } from "react"

import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog"
import { useMe, useProjects } from "@/lib/queries"
import { cn } from "@/lib/utils"

interface Command {
  id: string
  label: string
  group: "Go to" | "Projects" | "Actions"
  hint?: string
  run: () => void
}

/**
 * Jump to any page or project, or run an action, from the keyboard: Ctrl+K (⌘K on a Mac),
 * type, arrows, Enter. The input is an ARIA combobox that owns the list of results.
 */
export function CommandMenu({
  open,
  onOpenChange,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const router = useRouter()
  const { resolvedTheme, setTheme } = useTheme()
  const me = useMe()
  const projects = useProjects()
  const [search, setSearch] = useState("")
  const [active, setActive] = useState(0)
  const listId = useId()

  const commands = useMemo<Command[]>(() => {
    const go = (href: string) => () => router.push(href)
    const admin = me.data?.role === "admin"
    const pages: Command[] = [
      { id: "p-overview", label: "Overview", group: "Go to", run: go("/dashboard") },
      { id: "p-projects", label: "Projects", group: "Go to", run: go("/projects") },
      { id: "p-deployments", label: "Deployments", group: "Go to", run: go("/deployments") },
      { id: "p-analytics", label: "Analytics", group: "Go to", run: go("/analytics") },
      ...(admin
        ? [
            { id: "p-monitoring", label: "Monitoring", group: "Go to", run: go("/monitoring") },
            {
              id: "p-platform",
              label: "Platform settings",
              group: "Go to",
              run: go("/settings/platform"),
            },
          ]
        : []),
      { id: "p-account", label: "Account settings", group: "Go to", run: go("/settings/account") },
      { id: "p-docs", label: "Documentation", group: "Go to", run: go("/docs") },
    ] as Command[]
    const owned: Command[] = (projects.data ?? []).map((project) => ({
      id: `project-${project.slug}`,
      label: project.name,
      hint: project.repository?.url.replace(/^https:\/\/github\.com\//, ""),
      group: "Projects",
      run: go(`/projects/${project.slug}`),
    }))
    const actions: Command[] = [
      { id: "a-new", label: "New project", group: "Actions", run: go("/projects/new") },
      {
        id: "a-theme",
        label: resolvedTheme === "dark" ? "Switch to light theme" : "Switch to dark theme",
        group: "Actions",
        run: () => setTheme(resolvedTheme === "dark" ? "light" : "dark"),
      },
    ]
    return [...pages, ...owned, ...actions]
  }, [router, me.data?.role, projects.data, resolvedTheme, setTheme])

  const needle = search.trim().toLowerCase()
  const results = needle
    ? commands.filter((command) =>
        `${command.label} ${command.hint ?? ""}`.toLowerCase().includes(needle),
      )
    : commands
  const current = Math.min(active, Math.max(0, results.length - 1))

  function choose(command: Command | undefined) {
    if (!command) return
    onOpenChange(false)
    command.run()
  }

  function onKeyDown(event: React.KeyboardEvent<HTMLInputElement>) {
    if (event.key === "ArrowDown") {
      event.preventDefault()
      setActive((current + 1) % Math.max(1, results.length))
    } else if (event.key === "ArrowUp") {
      event.preventDefault()
      setActive((current - 1 + results.length) % Math.max(1, results.length))
    } else if (event.key === "Enter") {
      event.preventDefault()
      choose(results[current])
    } else if (event.key === "Home") {
      setActive(0)
    } else if (event.key === "End") {
      setActive(Math.max(0, results.length - 1))
    }
  }

  // Keep the highlighted result in view while moving with the arrows.
  useEffect(() => {
    if (!open) return
    document
      .getElementById(`${listId}-${results[current]?.id}`)
      ?.scrollIntoView({ block: "nearest" })
  }, [open, current, results, listId])

  let lastGroup = ""
  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        onOpenChange(next)
        if (!next) {
          setSearch("")
          setActive(0)
        }
      }}
    >
      <DialogContent className="top-[15%] translate-y-0 gap-0 overflow-hidden p-0 sm:max-w-lg">
        <DialogTitle className="sr-only">Go to</DialogTitle>
        <DialogDescription className="sr-only">
          Type to search pages, projects and actions. Use the arrow keys and Enter to choose.
        </DialogDescription>
        <div className="flex items-center gap-2 border-b px-3">
          <Search className="size-4 text-muted-foreground" aria-hidden="true" />
          <input
            role="combobox"
            aria-expanded="true"
            aria-controls={listId}
            aria-autocomplete="list"
            aria-activedescendant={
              results[current] ? `${listId}-${results[current].id}` : undefined
            }
            aria-label="Search pages, projects and actions"
            placeholder="Search pages, projects and actions"
            className="h-12 w-full bg-transparent text-sm outline-none placeholder:text-muted-foreground"
            value={search}
            onChange={(event) => {
              setSearch(event.target.value)
              setActive(0)
            }}
            onKeyDown={onKeyDown}
          />
        </div>
        <ul
          id={listId}
          role="listbox"
          aria-label="Results"
          className="max-h-80 overflow-y-auto p-2"
        >
          {results.length === 0 && (
            <li className="px-3 py-6 text-center text-sm text-muted-foreground">
              Nothing matches “{search.trim()}”.
            </li>
          )}
          {results.map((command, index) => {
            const heading = command.group !== lastGroup ? command.group : null
            lastGroup = command.group
            return (
              <li key={command.id} role="presentation">
                {heading && (
                  <p
                    className="px-3 pt-2 pb-1 text-xs font-medium text-muted-foreground"
                    aria-hidden="true"
                  >
                    {heading}
                  </p>
                )}
                <div
                  id={`${listId}-${command.id}`}
                  role="option"
                  aria-selected={index === current}
                  className={cn(
                    "flex cursor-pointer items-center justify-between gap-3 rounded-md px-3 py-2 text-sm",
                    index === current && "bg-accent",
                  )}
                  onMouseMove={() => setActive(index)}
                  onClick={() => choose(command)}
                >
                  <span className="min-w-0 truncate">
                    {command.label}
                    {command.hint && (
                      <span className="ml-2 text-xs text-muted-foreground">{command.hint}</span>
                    )}
                  </span>
                  {index === current && (
                    <CornerDownLeft className="size-3.5 text-muted-foreground" aria-hidden="true" />
                  )}
                </div>
              </li>
            )
          })}
        </ul>
      </DialogContent>
    </Dialog>
  )
}

/** Opens the menu on Ctrl+K or ⌘K anywhere in the dashboard. */
export function useCommandShortcut(open: () => void) {
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault()
        open()
      }
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [open])
}
