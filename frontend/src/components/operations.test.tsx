import { screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"

import { MonitoringView } from "@/app/(app)/monitoring/view"
import { AuditLog } from "@/components/admin/audit-log"
import { CommandMenu } from "@/components/shell/command-menu"
import type { AuditEvent, Monitoring } from "@/lib/api"
import { describeAgent, percent, seconds } from "@/lib/format"
import { makeProject, mockApi, renderApp } from "@/test/helpers"

const push = vi.fn()
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push, replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/",
  useParams: () => ({}),
}))

beforeEach(() => push.mockReset())

const admin = {
  id: "u1",
  email: "admin@example.com",
  full_name: "Admin",
  role: "admin",
  is_active: true,
  last_login_at: null,
  created_at: "2026-01-01T00:00:00Z",
}

describe("formatting", () => {
  it("names browsers and systems", () => {
    const edge =
      "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36 Edg/140.0"
    expect(describeAgent(edge)).toBe("Edge on Windows")
    expect(describeAgent("Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) Firefox/130.0")).toBe(
      "Firefox on macOS",
    )
    expect(describeAgent("curl/8.9.1")).toBe("curl")
    expect(describeAgent(null)).toBe("Unknown browser")
  })

  it("writes short durations and shares", () => {
    expect(seconds(1.234)).toBe("1.2s")
    expect(seconds(95)).toBe("1m 35s")
    expect(seconds(null)).toBe("—")
    expect(percent(0.875)).toBe("88%")
    expect(percent(null)).toBe("—")
  })
})

function event(id: number, summary: string): AuditEvent {
  return {
    id,
    action: "project.created",
    summary,
    created_at: "2026-01-01T00:00:00Z",
    user_email: "admin@example.com",
    project_name: null,
    ip_address: "172.18.0.1",
  }
}

describe("audit log", () => {
  it("pages through events and filters them on the server", async () => {
    const urls: string[] = []
    vi.stubGlobal("fetch", async (url: string) => {
      urls.push(url)
      const offset = Number(new URL(url, "http://x").searchParams.get("offset"))
      const items = Array.from({ length: offset ? 5 : 25 }, (_, index) =>
        event(100 - offset - index, `Event ${offset + index + 1}`),
      )
      return new Response(JSON.stringify({ items, total: 30 }))
    })
    renderApp(<AuditLog />)
    expect(await screen.findByText("Event 1")).toBeVisible()
    expect(screen.getByText("1 to 25 of 30")).toBeVisible()
    expect(screen.getAllByText("172.18.0.1")).toHaveLength(25)

    await userEvent.click(screen.getByRole("button", { name: "Older" }))
    expect(await screen.findByText("Event 26")).toBeVisible()
    expect(screen.getByText("26 to 30 of 30")).toBeVisible()
    expect(urls.at(-1)).toContain("offset=25")

    await userEvent.type(screen.getByRole("searchbox", { name: "Search the audit trail" }), "shop")
    await waitFor(() => expect(urls.at(-1)).toContain("search=shop"))
    expect(urls.at(-1)).toContain("offset=0")
  })
})

describe("command menu", () => {
  it("finds a project by name and opens it with the keyboard", async () => {
    mockApi({
      "GET /users/me": { body: admin },
      "GET /projects": {
        body: [
          makeProject(),
          makeProject({ name: "Blog", slug: "blog", id: "p2", repository: null }),
        ],
      },
    })
    renderApp(<CommandMenu open onOpenChange={() => {}} />)
    const input = screen.getByRole("combobox", { name: "Search pages, projects and actions" })
    await userEvent.type(input, "store")
    const list = screen.getByRole("listbox", { name: "Results" })
    await waitFor(() => expect(within(list).getAllByRole("option")).toHaveLength(1))
    expect(within(list).getByRole("option", { selected: true })).toHaveTextContent("Storefront")
    await userEvent.keyboard("{Enter}")
    expect(push).toHaveBeenCalledWith("/projects/storefront")
  })

  it("moves through results with the arrow keys and shows administrator pages", async () => {
    mockApi({ "GET /users/me": { body: admin }, "GET /projects": { body: [] } })
    renderApp(<CommandMenu open onOpenChange={() => {}} />)
    const input = screen.getByRole("combobox")
    await waitFor(() => expect(screen.getByRole("option", { name: "Monitoring" })).toBeVisible())
    await userEvent.type(input, "{ArrowDown}{ArrowDown}")
    expect(screen.getByRole("option", { selected: true })).toHaveTextContent("Deployments")
    expect(input).toHaveAttribute(
      "aria-activedescendant",
      screen.getByRole("option", { selected: true }).id,
    )
    await userEvent.type(input, "nothing like this")
    expect(screen.getByText(/Nothing matches/)).toBeVisible()
  })
})

const monitoring: Monitoring = {
  health: {
    status: "degraded",
    version: "0.1.0",
    checked_at: "2026-01-01T00:00:00Z",
    checks: [
      { name: "database", status: "ok", detail: "PostgreSQL answers.", latency_ms: 1.2 },
      {
        name: "build_worker",
        status: "error",
        detail: "No build worker is running, so deployments wait in the queue.",
        latency_ms: 0.8,
      },
    ],
  },
  builds: {
    window_hours: 24,
    finished: 4,
    succeeded: 3,
    failed: 1,
    cancelled: 0,
    success_rate: 0.75,
    queued: 0,
    active: 0,
    duration_p50: 32,
    duration_p95: 61,
    duration_max: 64,
    queue_wait_p50: 1.5,
    queue_wait_p95: 3,
    failures_by_step: [{ step: "build", count: 1 }],
    by_trigger: { manual: 4 },
    series: [{ start: "2026-01-01T00:00:00Z", succeeded: 3, failed: 1, cancelled: 0 }],
    recent_failures: [
      {
        id: "d9",
        number: 9,
        project: { id: "p1", name: "Storefront", slug: "storefront", is_fixture: false },
        error_message: "The build command failed with exit code 1.",
        failed_step: "build",
        finished_at: "2026-01-01T00:00:00Z",
      },
    ],
  },
  storage: {
    artifacts: 3,
    artifact_bytes: 90_000,
    content_bytes: 250_000,
    releases_available: 3,
    live_sites: 1,
    database_bytes: 12_000_000,
    log_lines: 420,
    open_sessions: 2,
  },
  host: {
    worker_id: "w1",
    reported_at: "2026-01-01T00:00:00Z",
    compose_project: "pweb-deployment",
    engine: { version: "28.5.1", os: "Docker Desktop", cpus: 8, memory_bytes: 8_000_000_000 },
    build_containers: 0,
    containers: [
      {
        name: "pweb-backend-1",
        service: "backend",
        image: "pweb-deployment/backend",
        state: "running",
        health: "healthy",
        status: "Up 5 minutes (healthy)",
        cpu_percent: 0.4,
        memory_bytes: 95_000_000,
        memory_limit_bytes: 536_870_912,
        pids: 9,
      },
    ],
  },
  workers: [],
  hosting_agents: [],
  routes: [{ route: "/api/projects", requests: 12, mean_ms: 8.5 }],
}

describe("monitoring page", () => {
  it("shows health, build results, failures and containers", async () => {
    mockApi({ "GET /users/me": { body: admin }, "GET /admin/monitoring": { body: monitoring } })
    renderApp(<MonitoringView />)
    expect(await screen.findByText("Some parts need attention")).toBeVisible()
    expect(screen.getByText(/No build worker is running/)).toBeVisible()
    expect(screen.getByText("75%")).toBeVisible()
    expect(screen.getByRole("link", { name: "Storefront 9" })).toHaveAttribute(
      "href",
      "/deployments/d9",
    )
    expect(screen.getByText("The build command failed with exit code 1.")).toBeVisible()
    expect(screen.getByText("Up 5 minutes (healthy)")).toBeVisible()
    expect(screen.getByText("/api/projects")).toBeVisible()
  })

  it("is only for administrators", async () => {
    mockApi({ "GET /users/me": { body: { ...admin, role: "member" } } })
    renderApp(<MonitoringView />)
    expect(await screen.findByText("Only administrators can open this")).toBeVisible()
  })
})
