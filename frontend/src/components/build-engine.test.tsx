import { screen, within } from "@testing-library/react"

import { Plan, Progress } from "@/app/(app)/deployments/[id]/view"
import { lineKind } from "@/app/(app)/deployments/[id]/logs/view"
import { STATUS, StatusLabel } from "@/components/deployments/status"
import { gitHubName } from "@/components/projects/github-source"
import type { BuildPlan, DeploymentStatus, LogLine } from "@/lib/api"
import { isActive, isFinished } from "@/lib/api"
import { initialLogStream, reduceLogStream } from "@/lib/log-stream"
import { projectSchema } from "@/lib/schemas"
import { makeDeployment, renderApp } from "@/test/helpers"

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/",
  useParams: () => ({ id: "d1" }),
}))

const line = (sequence: number, changes: Partial<LogLine> = {}): LogLine => ({
  sequence,
  stream: "stdout",
  step: "build",
  message: `line ${sequence}`,
  created_at: "2026-01-01T00:00:00Z",
  ...changes,
})

describe("statuses", () => {
  it("covers every status of the pipeline", () => {
    const all: DeploymentStatus[] = [
      "queued",
      "cloning",
      "installing",
      "building",
      "packaging",
      "ready",
      "failed",
      "cancelled",
    ]
    expect(Object.keys(STATUS).sort()).toEqual([...all].sort())
    expect(all.filter(isActive)).toEqual(["cloning", "installing", "building", "packaging"])
    expect(all.filter(isFinished)).toEqual(["ready", "failed", "cancelled"])
  })

  it("labels a status in words, not only with an icon", () => {
    renderApp(<StatusLabel status="packaging" />)
    expect(screen.getByText("Packaging")).toBeVisible()
  })
})

describe("Progress", () => {
  it("marks finished steps and the current one", () => {
    renderApp(<Progress deployment={makeDeployment({ status: "building" })} />)
    const steps = within(screen.getByRole("list", { name: "Build progress" })).getAllByRole(
      "listitem",
    )
    expect(steps.map((step) => step.textContent)).toEqual([
      "Queued (done)",
      "Clone (done)",
      "Install (done)",
      "Build",
      "Package",
      "Ready",
    ])
    expect(screen.getByText("Build").closest("[aria-current]")).toHaveAttribute(
      "aria-current",
      "step",
    )
  })

  it("says where a failed build stopped", () => {
    renderApp(<Progress deployment={makeDeployment({ status: "failed" })} />)
    expect(screen.getByText("Failed")).toBeVisible()
  })
})

describe("Plan", () => {
  const plan: BuildPlan = {
    framework: "vite",
    framework_label: "Vite + React",
    package_manager: "npm",
    install_command: "npm ci",
    install_directory: ".",
    build_command: "npm run build -- --base /app/",
    output_directory: "dist",
    node_version: "24",
    root_directory: ".",
    sources: {
      install_command: "detected",
      build_command: "project",
      output_directory: "detected",
      node_version: "detected",
    },
    warnings: ["Node.js 20 is not available."],
    unsupported: null,
  }

  it("shows what ran and where each value came from", () => {
    renderApp(<Plan plan={plan} />)
    expect(screen.getByText("Vite + React")).toBeVisible()
    expect(screen.getByText("npm run build -- --base /app/")).toBeVisible()
    expect(screen.getByText("project setting")).toBeVisible()
    expect(screen.getAllByText("detected")).toHaveLength(3)
    expect(screen.getByText("Warning: Node.js 20 is not available.")).toBeVisible()
  })

  it("explains an app that cannot be built as a static site", () => {
    const why = "This Next.js app renders pages on a server."
    renderApp(<Plan plan={{ ...plan, unsupported: why }} />)
    expect(screen.getByText(why)).toBeVisible()
  })
})

describe("log stream", () => {
  it("adds lines once, in order, across reconnects", () => {
    let state = reduceLogStream(initialLogStream, { type: "open" })
    state = reduceLogStream(state, { type: "lines", lines: [line(0), line(1)] })
    state = reduceLogStream(state, { type: "reconnecting" })
    state = reduceLogStream(state, { type: "lines", lines: [line(1), line(2)] })
    expect(state.lines.map((item) => item.sequence)).toEqual([0, 1, 2])
    expect(state.connection).toBe("reconnecting")
  })

  it("keeps the latest status and stops at the end", () => {
    let state = reduceLogStream(initialLogStream, {
      type: "status",
      status: "failed",
      error_message: "The build command failed with exit code 1.",
      duration_seconds: 31,
      cancel_requested: false,
    })
    state = reduceLogStream(state, { type: "end" })
    state = reduceLogStream(state, { type: "reconnecting" })
    expect(state).toMatchObject({ status: "failed", durationSeconds: 31, connection: "ended" })
  })

  it("tells errors and warnings apart", () => {
    expect(lineKind(line(0, { stream: "stderr", message: "SyntaxError: x" }))).toBe("error")
    expect(lineKind(line(0, { stream: "stderr", message: "npm warn deprecated x" }))).toBe(
      "warning",
    )
    expect(lineKind(line(0, { stream: "system", message: "Error: out of memory" }))).toBe("error")
    expect(lineKind(line(0, { stream: "system", message: "Framework: Vite" }))).toBe("system")
    expect(lineKind(line(0))).toBe("output")
  })
})

describe("project settings", () => {
  const base = {
    name: "Shop",
    install_command: "",
    build_command: "",
    output_directory: "",
    node_version: "auto" as const,
  }

  it("lets detection fill empty fields, but needs a folder for a named framework", () => {
    expect(projectSchema.safeParse({ ...base, framework: "auto" }).success).toBe(true)
    const named = projectSchema.safeParse({ ...base, framework: "vite" })
    expect(named.success).toBe(false)
    expect(named.error?.issues[0]?.path).toEqual(["output_directory"])
    const escape = projectSchema.safeParse({ ...base, framework: "auto", output_directory: "../x" })
    expect(escape.success).toBe(false)
  })
})

describe("gitHubName", () => {
  it.each([
    ["https://github.com/acme/site", "acme/site"],
    ["https://github.com/acme/site.git", "acme/site"],
    ["https://github.com/acme/site/", "acme/site"],
    ["https://gitlab.com/acme/site", null],
    ["https://github.com/acme", null],
  ])("reads %s", (url, expected) => {
    expect(gitHubName(url)).toBe(expected)
  })
})
