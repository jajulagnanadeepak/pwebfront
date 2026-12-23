import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { render } from "@testing-library/react"
import type { ReactNode } from "react"
import { vi } from "vitest"

import { Toaster } from "@/components/ui/sonner"
import { TooltipProvider } from "@/components/ui/tooltip"
import type {
  Deployment,
  DeploymentDetail,
  Hosting,
  DeploymentRef,
  DeploymentStatus,
  PlatformInfo,
  Project,
} from "@/lib/api"

export function renderApp(ui: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <TooltipProvider>{ui}</TooltipProvider>
      <Toaster />
    </QueryClientProvider>,
  )
}

type Reply = { status?: number; body: unknown }

/** Answers fetch from a table of "METHOD /path" keys and records the calls. */
export function mockApi(replies: Record<string, Reply>) {
  const calls: { key: string; body: unknown }[] = []
  vi.stubGlobal("fetch", async (url: string, init: RequestInit = {}) => {
    const key = `${init.method ?? "GET"} ${url.replace("/api", "").split("?")[0]}`
    calls.push({ key, body: init.body ? JSON.parse(init.body as string) : undefined })
    const reply = replies[key]
    if (!reply) throw new Error(`Unexpected request: ${key}`)
    return new Response(JSON.stringify(reply.body), { status: reply.status ?? 200 })
  })
  return calls
}

export const platformInfo: PlatformInfo = {
  version: "0.1.0",
  registration_open: true,
  needs_first_account: false,
  build_engine_available: false,
  github_configured: false,
  sites_domain: "pweb.localhost",
  hosting_available: true,
  frameworks: [
    {
      id: "vite",
      name: "Vite",
      install_command: "npm ci",
      build_command: "npm run build",
      output_directory: "dist",
    },
  ],
}

export function build(number: number, status: DeploymentStatus, seconds?: number): DeploymentRef {
  return {
    id: `build-${number}`,
    number,
    status,
    environment: "production",
    created_at: "2026-01-01T00:00:00Z",
    duration_seconds: seconds ?? null,
  }
}

export function makeDeployment(changes: Partial<DeploymentDetail> = {}): DeploymentDetail {
  return {
    ...build(4, "building", 12),
    project: { id: "p1", name: "Storefront", slug: "storefront", is_fixture: false },
    branch: "main",
    commit_sha: "a".repeat(40),
    commit_message: "Add size guide",
    commit_author: "octo",
    error_message: null,
    is_live: false,
    started_at: "2026-01-01T00:00:02Z",
    finished_at: null,
    attempt: 1,
    cancel_requested: false,
    trigger: "manual",
    release_status: null,
    release_error: null,
    is_published: false,
    published_at: null,
    activated_at: null,
    url: null,
    artifacts: [],
    log_line_count: 0,
    build_plan: null,
    ...changes,
  }
}

export function makeProject(changes: Partial<Project> = {}): Project {
  return {
    id: "p1",
    name: "Storefront",
    slug: "storefront",
    framework: "vite",
    install_command: "npm ci",
    build_command: "npm run build",
    output_directory: "dist",
    node_version: "24",
    is_fixture: false,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    repository: {
      provider: "github",
      url: "https://github.com/acme/storefront",
      default_branch: "main",
      root_directory: ".",
      full_name: "acme/storefront",
      is_private: false,
      github_app_access: false,
      updated_at: "2026-01-01T00:00:00Z",
    },
    default_hostname: "storefront.pweb.localhost",
    subdomain: "storefront",
    production_url: "https://storefront.pweb.localhost",
    production_http_url: "http://storefront.pweb.localhost",
    auto_publish: true,
    spa_fallback: false,
    auto_deploy: false,
    is_live: false,
    live_deployment: null,
    recent_builds: [],
    ...changes,
  }
}

/** A ready, published production deployment. */
export function readyDeployment(
  number: number,
  changes: Partial<Deployment> = {},
): DeploymentDetail {
  return makeDeployment({
    ...build(number, "ready", 30),
    id: `d${number}`,
    finished_at: "2026-01-01T00:01:00Z",
    release_status: "available",
    is_published: true,
    published_at: "2026-01-01T00:01:01Z",
    url: `https://storefront--${number}.pweb.localhost`,
    ...changes,
  })
}

export function makeHosting(changes: Partial<Hosting> = {}): Hosting {
  return {
    subdomain: "storefront",
    production_hostname: "storefront.pweb.localhost",
    production_url: "https://storefront.pweb.localhost",
    production_http_url: "http://storefront.pweb.localhost",
    live: null,
    auto_publish: true,
    spa_fallback: false,
    webhook: {
      enabled: false,
      has_secret: false,
      url: "http://localhost:3000/api/webhooks/github/p1",
      branch: "main",
      app_webhooks: false,
    },
    routes: [],
    history: [],
    agent_available: true,
    https: true,
    local: true,
    ...changes,
  }
}
