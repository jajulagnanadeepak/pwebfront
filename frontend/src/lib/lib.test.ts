import { api, ApiError } from "@/lib/api"
import { duration, fileSize, plural, shortDay, timeAgo } from "@/lib/format"
import { domainSchema, repositorySchema, signUpSchema, variableSchema } from "@/lib/schemas"
import { isProtected, loginPath, safeNext } from "@/lib/session"
import { mockApi } from "@/test/helpers"

describe("safeNext", () => {
  it("keeps pages of this app", () => {
    expect(safeNext("/projects/shop?tab=1")).toBe("/projects/shop?tab=1")
  })

  it.each([
    null,
    "",
    "https://evil.example/dashboard",
    "//evil.example/dashboard",
    "/\\evil.example/dashboard",
    "javascript:alert(1)",
    "/login",
    "/dashboards-elsewhere",
  ])("falls back to the dashboard for %s", (next) => {
    expect(safeNext(next)).toBe("/dashboard")
  })

  it("round-trips through the login path", () => {
    expect(loginPath("/deployments?status=failed")).toBe(
      "/login?next=%2Fdeployments%3Fstatus%3Dfailed",
    )
    expect(isProtected("/docs")).toBe(false)
  })
})

describe("format", () => {
  it("formats durations, sizes, counts and days", () => {
    expect(duration(null)).toBe("Not built")
    expect(duration(59.6)).toBe("1m 0s")
    expect(duration(42)).toBe("42s")
    expect(fileSize(999)).toBe("999 B")
    expect(fileSize(1_500_000)).toBe("1.5 MB")
    expect(plural(1, "line")).toBe("1 line")
    expect(plural(0, "line")).toBe("0 lines")
    expect(shortDay("2026-03-01")).toBe("Mar 1")
  })

  it("formats relative times", () => {
    const now = Date.parse("2026-01-02T00:00:00Z")
    expect(timeAgo("2026-01-01T23:59:40Z", now)).toBe("just now")
    expect(timeAgo("2026-01-01T21:00:00Z", now)).toBe("3 hours ago")
    expect(timeAgo("2026-01-01T00:00:00Z", now)).toBe("yesterday")
  })
})

describe("schemas", () => {
  const repository = { default_branch: "main", root_directory: "." }

  it("accepts HTTPS repositories and rejects credentials and other schemes", () => {
    const valid = (url: string) => repositorySchema.safeParse({ ...repository, url }).success
    expect(valid("https://github.com/acme/app")).toBe(true)
    expect(valid("https://token@github.com/acme/app")).toBe(false)
    expect(valid("git@github.com:acme/app.git")).toBe(false)
    expect(valid("https://github.com/acme")).toBe(false)
  })

  it("rejects paths outside the repository", () => {
    const url = "https://github.com/acme/app"
    const parsed = repositorySchema.safeParse({ ...repository, url, root_directory: "../x" })
    expect(parsed.success).toBe(false)
  })

  it("checks variables, domains and passwords", () => {
    const variable = { value: "", environment: "production" }
    expect(variableSchema.safeParse({ ...variable, key: "API_URL" }).success).toBe(true)
    expect(variableSchema.safeParse({ ...variable, key: "1API" }).success).toBe(false)
    expect(domainSchema.safeParse({ hostname: "www.example.com" }).success).toBe(true)
    expect(domainSchema.safeParse({ hostname: "https://example.com" }).success).toBe(false)
    const account = { full_name: "Ada", email: "ada@example.com", password: "too short" }
    expect(signUpSchema.safeParse(account).success).toBe(false)
  })
})

describe("api", () => {
  it("turns the API's error shape into an ApiError", async () => {
    const error = { code: "email_taken", message: "Taken.", fields: { email: "Taken." } }
    mockApi({ "POST /auth/signup": { status: 409, body: { error } } })
    const failure = await api("/auth/signup", { method: "POST", body: {} }).catch((e) => e)
    expect(failure).toBeInstanceOf(ApiError)
    expect(failure).toMatchObject({ status: 409, ...error })
  })

  it("explains a network failure", async () => {
    vi.stubGlobal("fetch", () => Promise.reject(new TypeError("Failed to fetch")))
    await expect(api("/projects")).rejects.toMatchObject({ code: "unreachable" })
  })
})
