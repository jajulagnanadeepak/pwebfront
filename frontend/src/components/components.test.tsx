import { screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"

import { AddVariable } from "@/app/(app)/projects/[slug]/variables/view"
import { LoginView, SignUpView } from "@/app/(public)/auth-forms"
import { DailyChart } from "@/components/daily-chart"
import { barLength, BuildTrace, traceSummary } from "@/components/deployments/build-trace"
import { NewDeploymentDialog } from "@/components/deployments/new-deployment-dialog"
import { Confirm } from "@/components/forms/confirm"
import { ProjectCard } from "@/components/projects/project-card"
import { QueryView } from "@/components/states"
import { ApiError } from "@/lib/api"
import { build, makeProject, mockApi, platformInfo, renderApp } from "@/test/helpers"

const push = vi.fn()
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push, replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/",
  useParams: () => ({ slug: "storefront" }),
}))

const info = { "GET /platform/info": { body: platformInfo } }

beforeEach(() => push.mockReset())

describe("BuildTrace", () => {
  it("describes the builds in words", () => {
    const builds = [build(3, "queued"), build(2, "failed", 5), build(1, "ready", 10)]
    expect(traceSummary(builds)).toBe("Last 3 deployments: 1 ready, 1 failed, 1 did not run")
    expect(traceSummary([build(2, "installing"), build(1, "ready", 3)])).toBe(
      "Last 2 deployments: 1 ready, 0 failed, 1 running",
    )
    expect(traceSummary([])).toBe("No deployments yet")
    renderApp(<BuildTrace builds={builds} />)
    expect(screen.getByRole("img")).toHaveAccessibleName(traceSummary(builds))
  })

  it("scales bars to the slowest build and keeps short ones visible", () => {
    expect(barLength(build(1, "ready", 50), 100)).toBe(50)
    expect(barLength(build(1, "ready", 1), 100)).toBe(8)
    expect(barLength(build(1, "queued"), 0)).toBe(8)
  })

  it("links to each deployment, oldest first, when interactive", () => {
    renderApp(<BuildTrace interactive builds={[build(2, "failed", 5), build(1, "ready", 9)]} />)
    const links = screen.getAllByRole("link")
    expect(links.map((link) => link.getAttribute("href"))).toEqual([
      "/deployments/build-1",
      "/deployments/build-2",
    ])
    expect(links[1]).toHaveAccessibleName("Deployment 2, Failed")
  })
})

describe("ProjectCard", () => {
  it("labels sample data and nothing else", () => {
    const { rerender } = renderApp(<ProjectCard project={makeProject({ is_fixture: true })} />)
    expect(screen.getByText("Sample data")).toBeVisible()
    rerender(<ProjectCard project={makeProject()} />)
    expect(screen.queryByText("Sample data")).not.toBeInTheDocument()
    expect(screen.getByText("Never deployed")).toBeVisible()
  })
})

describe("DailyChart", () => {
  it("offers the same numbers as a table", () => {
    renderApp(
      <DailyChart
        daily={[
          { day: "2026-01-01", succeeded: 0, failed: 0 },
          { day: "2026-01-02", succeeded: 3, failed: 1 },
        ]}
      />,
    )
    const rows = within(screen.getByRole("table", { hidden: true })).getAllByRole("row", {
      hidden: true,
    })
    expect(rows).toHaveLength(2)
    expect(rows[1]).toHaveTextContent("Jan 231")
  })
})

describe("QueryView", () => {
  it("shows loading, then a retry on errors, but no retry when something is missing", async () => {
    const refetch = vi.fn()
    const view = (error: unknown) => (
      <QueryView query={{ data: undefined, error, refetch }}>{() => null}</QueryView>
    )
    const { rerender } = renderApp(view(null))
    expect(screen.getByRole("status", { name: "Loading" })).toBeInTheDocument()

    rerender(view(new ApiError(500, "internal_error", "Something failed.")))
    expect(screen.getByRole("alert")).toHaveTextContent("Something failed.")
    await userEvent.click(screen.getByRole("button", { name: "Try again" }))
    expect(refetch).toHaveBeenCalledOnce()

    rerender(view(new ApiError(404, "not_found", "Project not found.")))
    expect(screen.queryByRole("button")).not.toBeInTheDocument()
  })
})

describe("LoginView", () => {
  it("validates before it sends anything", async () => {
    const calls = mockApi({})
    renderApp(<LoginView />)
    await userEvent.click(screen.getByRole("button", { name: "Log in" }))
    expect(await screen.findByText("Enter a valid email address.")).toBeVisible()
    expect(screen.getByLabelText("Email")).toBeInvalid()
    expect(calls).toHaveLength(0)
  })

  it("shows why a login failed", async () => {
    const error = {
      code: "invalid_credentials",
      message: "The email or password is incorrect.",
      fields: {},
    }
    mockApi({ "POST /auth/login": { status: 401, body: { error } } })
    renderApp(<LoginView />)
    await userEvent.type(screen.getByLabelText("Email"), "ada@example.com")
    await userEvent.type(screen.getByLabelText("Password"), "wrong")
    await userEvent.click(screen.getByRole("button", { name: "Log in" }))
    expect(await screen.findByRole("alert")).toHaveTextContent(error.message)
  })
})

describe("SignUpView", () => {
  it("puts a server error next to its field", async () => {
    const message = "An account with this email already exists."
    const error = { code: "email_taken", message, fields: { email: message } }
    mockApi({ ...info, "POST /auth/signup": { status: 409, body: { error } } })
    renderApp(<SignUpView />)
    await userEvent.type(screen.getByLabelText("Name"), "Ada")
    await userEvent.type(screen.getByLabelText("Email"), "ada@example.com")
    await userEvent.type(screen.getByLabelText("Password"), "a long password")
    await userEvent.click(screen.getByRole("button", { name: "Create account" }))
    await waitFor(() => expect(screen.getByLabelText("Email")).toBeInvalid())
    expect(screen.getByLabelText("Email")).toHaveAccessibleDescription(message)
  })

  it("replaces the form when sign-up is closed", async () => {
    mockApi({ "GET /platform/info": { body: { ...platformInfo, registration_open: false } } })
    renderApp(<SignUpView />)
    expect(await screen.findByText("Sign-up is turned off")).toBeVisible()
    expect(screen.queryByLabelText("Email")).not.toBeInTheDocument()
  })
})

describe("NewDeploymentDialog", () => {
  const open = async (projects = [makeProject()]) => {
    renderApp(
      <NewDeploymentDialog projects={projects}>
        <button>New deployment</button>
      </NewDeploymentDialog>,
    )
    await userEvent.click(screen.getByRole("button", { name: "New deployment" }))
  }

  it("says when no worker runs, then queues a request", async () => {
    const path = "POST /projects/storefront/deployments"
    const calls = mockApi({ ...info, [path]: { status: 201, body: { id: "d1", number: 1 } } })
    await open()
    expect(await screen.findByText("No build worker is running.")).toBeVisible()
    await userEvent.click(screen.getByRole("button", { name: "Deploy" }))
    await waitFor(() => expect(push).toHaveBeenCalledWith("/deployments/d1"))
    expect(calls.find((call) => call.key === path)?.body).toEqual({
      environment: "production",
      branch: null,
    })
  })

  it("stays quiet about workers while one is running", async () => {
    mockApi({ "GET /platform/info": { body: { ...platformInfo, build_engine_available: true } } })
    await open()
    expect(await screen.findByRole("button", { name: "Deploy" })).toBeVisible()
    expect(screen.queryByText("No build worker is running.")).not.toBeInTheDocument()
  })

  it("asks for a repository when there is none", async () => {
    mockApi(info)
    await open([makeProject({ repository: null })])
    expect(screen.queryByRole("button", { name: "Deploy" })).not.toBeInTheDocument()
    expect(screen.getByRole("link", { name: "Connect a repository" })).toHaveAttribute(
      "href",
      "/projects/storefront/settings",
    )
  })
})

describe("AddVariable", () => {
  it("hides the value while typing and clears it once saved", async () => {
    const path = "POST /projects/storefront/variables"
    const calls = mockApi({ [path]: { status: 201, body: {} } })
    renderApp(<AddVariable slug="storefront" />)
    const value = screen.getByLabelText("Value")
    expect(value).toHaveAttribute("type", "password")
    await userEvent.type(screen.getByLabelText("Name"), "API_URL")
    await userEvent.type(value, "https://api.example.com")
    await userEvent.click(screen.getByRole("button", { name: "Add variable" }))
    await waitFor(() => expect(value).toHaveValue(""))
    expect(calls[0]!.body).toEqual({
      key: "API_URL",
      value: "https://api.example.com",
      environment: "production",
    })
  })
})

describe("Confirm", () => {
  it("needs the exact name, and stays open when the action fails", async () => {
    const onConfirm = vi.fn().mockRejectedValue(new Error("The server said no."))
    renderApp(
      <Confirm
        trigger={<button>Delete</button>}
        title="Delete it?"
        description="Gone for good."
        action="Delete project"
        typeToConfirm="shop"
        onConfirm={onConfirm}
      />,
    )
    await userEvent.click(screen.getByRole("button", { name: "Delete" }))
    const action = screen.getByRole("button", { name: "Delete project" })
    expect(action).toBeDisabled()
    await userEvent.type(screen.getByLabelText("Type shop to confirm"), "shop")
    await userEvent.click(action)
    expect(onConfirm).toHaveBeenCalledOnce()
    expect(await screen.findByText("The server said no.")).toBeInTheDocument()
    expect(screen.getByText("Delete it?")).toBeVisible()
  })
})
