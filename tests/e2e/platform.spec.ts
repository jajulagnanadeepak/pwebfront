import { createProject, expect, PASSWORD, test } from "./account.js";

// Phase 4: health, security headers, keyboard navigation, sessions, and what members can see.

test("the platform reports its health, and every part is working", async ({
  request,
}) => {
  const response = await request.get("/api/health");
  expect(response.status()).toBe(200);
  const health = await response.json();
  const names = health.checks.map((check: { name: string }) => check.name);
  expect(names).toEqual(
    expect.arrayContaining([
      "database",
      "migrations",
      "build_worker",
      "hosting_agent",
      "build_queue",
      "containers",
      "gateway",
      "sites",
    ]),
  );
  expect(
    health.checks.filter((c: { status: string }) => c.status !== "ok"),
  ).toEqual([]);
  expect(health.status).toBe("ok");
});

test("pages and the API send security headers", async ({ request }) => {
  const page = await request.get("/login");
  expect(page.headers()["content-security-policy"]).toContain(
    "frame-ancestors 'none'",
  );
  expect(page.headers()["content-security-policy"]).toContain(
    "default-src 'self'",
  );
  expect(page.headers()["x-frame-options"]).toBe("DENY");
  const api = await request.get("/api/platform/info");
  expect(api.headers()["x-request-id"]).toMatch(/^[0-9a-f]{32}$/);
  expect(api.headers()["cache-control"]).toBe("no-store");
});

test("the command menu opens a project from the keyboard", async ({
  account: { page },
}) => {
  const { slug } = await createProject(page, "Keyboard shop");
  await page.goto("/dashboard");
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
  await page.keyboard.press("Control+k");
  const search = page.getByRole("combobox", {
    name: "Search pages, projects and actions",
  });
  await expect(search).toBeFocused();
  await search.fill("keyboard");
  await expect(page.getByRole("option", { selected: true })).toContainText(
    "Keyboard shop",
  );
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(new RegExp(`/projects/${slug}$`));
});

test("another browser's session can be ended from account settings", async ({
  account: { page, email },
  browser,
}) => {
  const other = await browser.newContext();
  const login = await other.request.post("/api/auth/login", {
    data: { email, password: PASSWORD },
  });
  expect(login.status()).toBe(200);
  expect((await other.request.get("/api/users/me")).status()).toBe(200);

  await page.goto("/settings/account");
  await expect(page.getByText("This browser")).toBeVisible();
  const signOut = page.getByRole("button", { name: "Sign out", exact: true });
  await expect(signOut).toHaveCount(1);
  await signOut.click();
  await expect(page.getByText("Signed out that session")).toBeVisible();
  await expect(signOut).toHaveCount(0);
  expect((await other.request.get("/api/users/me")).status()).toBe(401);
  await other.close();
  // This browser is still signed in.
  expect((await page.request.get("/api/users/me")).status()).toBe(200);
});

test("logging out ends the session on the server", async ({
  account: { page },
}) => {
  const cookies = await page.context().cookies();
  const session = cookies.find((cookie) => cookie.name === "pweb_session")!;
  await page.request.post("/api/auth/logout");
  const replay = await page.request.get("/api/users/me", {
    headers: { Cookie: `pweb_session=${session.value}` },
  });
  expect(replay.status()).toBe(401);
});

test("monitoring and metrics are for administrators only", async ({
  account: { page },
}) => {
  await page.goto("/monitoring");
  await expect(
    page.getByText("Only administrators can open this"),
  ).toBeVisible();
  await expect(page.getByRole("link", { name: "Monitoring" })).toHaveCount(0);
  expect((await page.request.get("/api/metrics")).status()).toBe(403);
  expect((await page.request.get("/api/admin/monitoring")).status()).toBe(403);
});
