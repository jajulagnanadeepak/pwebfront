import { screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"

import { SwitchButton, switchKind } from "@/components/hosting/deployment-actions"
import { ProductionPanel } from "@/components/hosting/production-panel"
import { serveState, ServeLabel } from "@/components/hosting/release"
import { RoutesList } from "@/components/hosting/settings"
import { subdomainSchema } from "@/lib/schemas"
import {
  build,
  makeHosting,
  makeProject,
  mockApi,
  readyDeployment,
  renderApp,
} from "@/test/helpers"

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/",
  useParams: () => ({ slug: "storefront" }),
}))

afterEach(() => vi.unstubAllGlobals())

describe("serve state", () => {
  it("names what hosting does with a deployment", () => {
    expect(serveState(readyDeployment(1, { is_live: true }))).toBe("live")
    expect(serveState(readyDeployment(1))).toBe("published")
    expect(serveState(readyDeployment(1, { is_published: false }))).toBe("unpublished")
    expect(serveState(readyDeployment(1, { release_status: "pending" }))).toBe("publishing")
    expect(serveState(readyDeployment(1, { release_status: "failed" }))).toBe("failed")
    expect(serveState(readyDeployment(1, { release_status: "removed" }))).toBe("removed")
    expect(serveState(readyDeployment(1, { status: "failed", release_status: null }))).toBe("none")
  })

  it("says it in words", () => {
    renderApp(<ServeLabel deployment={readyDeployment(1, { is_live: true })} />)
    expect(screen.getByText("Live")).toBeVisible()
  })
})

describe("switching production", () => {
  it("offers make live, roll back, or nothing", () => {
    expect(switchKind(readyDeployment(5), 3)).toBe("promote")
    expect(switchKind(readyDeployment(2), 3)).toBe("rollback")
    expect(switchKind(readyDeployment(2), null)).toBe("promote")
    expect(switchKind(readyDeployment(3, { is_live: true }), 3)).toBeNull()
    expect(switchKind(readyDeployment(2, { environment: "preview" }), 3)).toBeNull()
    expect(switchKind(readyDeployment(2, { release_status: "removed" }), 3)).toBeNull()
    expect(switchKind(readyDeployment(2, { status: "failed" }), 3)).toBeNull()
  })

  it("rolls back after confirming what changes", async () => {
    const calls = mockApi({
      "POST /deployments/d2/activate": { body: readyDeployment(2, { is_live: true }) },
      "GET /projects/storefront/hosting": { body: makeHosting() },
    })
    renderApp(<SwitchButton deployment={readyDeployment(2)} liveNumber={3} />)
    await userEvent.click(screen.getByRole("button", { name: "Roll back" }))
    expect(screen.getByText(/Automatic publishing pauses/)).toBeVisible()
    const confirm = screen.getAllByRole("button", { name: "Roll back" }).at(-1)!
    await userEvent.click(confirm)
    await waitFor(() =>
      expect(calls.map((call) => call.key)).toContain("POST /deployments/d2/activate"),
    )
    expect(await screen.findByText("Rolled back to deployment 2")).toBeVisible()
  })
})

describe("ProductionPanel", () => {
  it("shows the live deployment with its address, visit and copy", async () => {
    const live = readyDeployment(3, {
      is_live: true,
      activated_at: "2026-01-01T00:02:00Z",
      commit_message: "Add size guide",
    })
    mockApi({ "GET /projects/storefront/hosting": { body: makeHosting({ live }) } })
    renderApp(<ProductionPanel project={makeProject({ recent_builds: [build(3, "ready")] })} />)
    expect(await screen.findByText("Live: deployment 3")).toBeVisible()
    const links = screen.getAllByRole("link", { name: /storefront\.pweb\.localhost/ })
    expect(links[0]).toHaveAttribute("href", "https://storefront.pweb.localhost")
    expect(
      screen.getByRole("button", { name: "Copy https://storefront.pweb.localhost" }),
    ).toBeVisible()
    expect(screen.getByRole("link", { name: "http://storefront.pweb.localhost" })).toBeVisible()
    expect(screen.getByRole("button", { name: "Take offline" })).toBeVisible()
    expect(screen.getByRole("button", { name: "Redeploy" })).toBeVisible()
  })

  it("is honest when nothing is live, publishing is paused, or no agent runs", async () => {
    mockApi({
      "GET /projects/storefront/hosting": {
        body: makeHosting({ auto_publish: false, agent_available: false }),
      },
    })
    renderApp(<ProductionPanel project={makeProject({ recent_builds: [build(1, "ready")] })} />)
    expect(await screen.findByText("Offline")).toBeVisible()
    expect(screen.getByText(/Automatic publishing is paused/)).toBeVisible()
    expect(screen.getByText(/No hosting agent is running/)).toBeVisible()
    expect(screen.queryByRole("button", { name: "Take offline" })).not.toBeInTheDocument()
  })

  it("redeploys", async () => {
    const calls = mockApi({
      "GET /projects/storefront/hosting": { body: makeHosting() },
      "POST /projects/storefront/redeploy": { status: 201, body: readyDeployment(4) },
    })
    renderApp(<ProductionPanel project={makeProject()} />)
    await userEvent.click(await screen.findByRole("button", { name: "Redeploy" }))
    expect(await screen.findByText("Deployment 4 queued")).toBeVisible()
    expect(calls.find((c) => c.key === "POST /projects/storefront/redeploy")?.body).toEqual({
      deployment_id: null,
    })
  })
})

describe("routes and addresses", () => {
  it("lists every address with the deployment it serves", () => {
    renderApp(
      <RoutesList
        hosting={makeHosting({
          routes: [
            {
              hostname: "storefront.pweb.localhost",
              url: "https://storefront.pweb.localhost",
              http_url: "http://storefront.pweb.localhost",
              kind: "production",
              deployment_id: "d3",
              deployment_number: 3,
            },
          ],
        })}
      />,
    )
    expect(screen.getByText("Production")).toBeVisible()
    expect(screen.getByText("Deployment 3")).toBeVisible()
  })

  it("checks a subdomain as the API does", () => {
    const valid = (subdomain: string) => subdomainSchema.safeParse({ subdomain }).success
    expect(valid("my-shop")).toBe(true)
    expect(valid("My-Shop")).toBe(true)
    expect(valid("a--b")).toBe(false)
    expect(valid("-shop")).toBe(false)
    expect(valid("x".repeat(51))).toBe(false)
    expect(valid("has space")).toBe(false)
  })
})
