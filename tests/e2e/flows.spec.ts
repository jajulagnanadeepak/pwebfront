import { randomUUID } from "node:crypto";

import {
  createProject,
  expect,
  PASSWORD,
  SAMPLE_REPOSITORY,
  test,
} from "./account.js";

test("sign up, log out, and log in to the page that was asked for", async ({
  page,
}) => {
  const email = `e2e-${randomUUID()}@example.com`;
  await page.goto("/signup");
  await page.getByLabel("Name").fill("Browser Test");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Create account" }).click();
  // Signing up hashes the password with Argon2, slow on purpose; on a busy machine the
  // dashboard can take a few seconds more.
  await expect(
    page.getByRole("heading", { name: "Create your first project" }),
  ).toBeVisible({ timeout: 15_000 });

  await page.getByRole("button", { name: /Browser Test/ }).click();
  await page.getByRole("menuitem", { name: "Log out" }).click();
  await expect(page).toHaveURL(/\/login$/);

  await page.goto("/settings/account");
  await expect(page).toHaveURL(/\/login\?next=/);
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(
    page.getByRole("heading", { name: "Account settings" }),
  ).toBeVisible();

  await page.getByRole("button", { name: "Delete account" }).click();
  await page.getByLabel("Your password").fill(PASSWORD);
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Delete account" })
    .click();
  await expect(page).toHaveURL(/\/$/);
});

test("choosing a framework fills in its commands", async ({
  account: { page },
}) => {
  await page.goto("/projects/new");
  await expect(page.getByLabel("Framework")).toHaveText("Detect automatically");
  await expect(page.getByLabel("Output folder")).toHaveValue("");
  await page.getByLabel("Framework").click();
  await page.getByRole("option", { name: "Next.js (static export)" }).click();
  await expect(page.getByLabel("Output folder")).toHaveValue("out");
  await expect(page.getByLabel("Build command")).toHaveValue("npm run build");
});

test("deploy a public GitHub repository and watch its build live", async ({
  account: { page },
}) => {
  test.setTimeout(240_000);
  await page.goto("/projects/new");
  await page.getByLabel("Project name").fill("Browser shop");
  await page.getByLabel("Repository URL").fill(SAMPLE_REPOSITORY);
  await page.getByRole("button", { name: "Check repository" }).click();
  // Read through GitHub's API without cloning: branches and a detection preview.
  await expect(
    page.getByRole("status", { name: "Detection preview" }),
  ).toContainText("Plain HTML", { timeout: 20_000 });
  await expect(page.getByLabel("Branch to deploy")).toBeVisible();
  await page.getByRole("button", { name: "Create project" }).click();
  await expect(
    page.getByRole("heading", { name: "Browser shop" }),
  ).toBeVisible();
  await expect(page.getByText("Never deployed")).toBeVisible();

  await page.getByRole("button", { name: "New deployment" }).click();
  await page.getByRole("button", { name: "Deploy" }).click();
  await expect(page).toHaveURL(/\/deployments\/[0-9a-f-]{36}$/);
  await expect(
    page.getByRole("list", { name: "Build progress" }),
  ).toBeVisible();

  // The deployment page refreshes by itself until the worker has finished; the download
  // link only exists once the artifact is stored.
  const download = page.getByRole("link", { name: "Download .tar.gz" });
  await expect(download).toBeVisible({ timeout: 180_000 });
  await expect(download).toHaveAttribute(
    "href",
    /\/api\/deployments\/.+\/artifact$/,
  );
  await expect(
    page.getByRole("list", { name: "Build progress" }),
  ).toContainText("Ready (done)");
  await expect(page.getByText(/^\d+ files$/)).toBeVisible();
  await expect(page.getByText("Plain HTML")).toBeVisible();

  await page.getByRole("link", { name: "Build logs" }).click();
  const log = page.getByRole("log", { name: "Build log" });
  await expect(log).toContainText(`Cloning ${SAMPLE_REPOSITORY} at main`);
  await expect(log).toContainText("Framework: Plain HTML");
  await expect(log).toContainText(
    "Removed the build's containers and workspace.",
  );
  // The connection line under the title, not the log line with the same words.
  await expect(
    page.getByRole("status").filter({ hasText: /^Finished in \d/ }),
  ).toBeVisible();

  await page.getByLabel("Step").click();
  await page.getByRole("option", { name: "Clone" }).click();
  await expect(log).not.toContainText("Framework: Plain HTML");
});

test("a saved variable never comes back to the browser", async ({
  account: { page },
}) => {
  const { slug } = await createProject(page);
  const secret = `secret-${randomUUID()}`;
  const responses: Promise<string>[] = [];
  page.on("response", (response) => {
    if (response.url().includes("/variables"))
      responses.push(response.text().catch(() => ""));
  });

  await page.goto(`/projects/${slug}/variables`);
  await page.getByLabel("Name").fill("VITE_API_URL");
  await page.getByLabel("Value").fill(secret);
  await page.getByRole("button", { name: "Add variable" }).click();
  await expect(
    page.getByRole("cell", { name: "VITE_API_URL", exact: true }),
  ).toBeVisible();
  await page.reload();
  await expect(
    page.getByRole("cell", { name: "VITE_API_URL", exact: true }),
  ).toBeVisible();

  expect(await page.content()).not.toContain(secret);
  const bodies = await Promise.all(responses);
  expect(bodies.length).toBeGreaterThan(1);
  for (const body of bodies) expect(body).not.toContain(secret);
});

test("add a domain, then delete the project", async ({ account: { page } }) => {
  const { slug } = await createProject(page);
  await page.goto(`/projects/${slug}/domains`);
  await page.getByLabel("Domain", { exact: true }).fill("Shop.Example.com");
  await page.getByRole("button", { name: "Add domain" }).click();
  await expect(
    page.getByRole("heading", { name: "shop.example.com" }),
  ).toBeVisible();
  await expect(page.getByText("_pweb.shop.example.com")).toBeVisible();

  await page.getByRole("link", { name: "Settings", exact: true }).click();
  await page.getByRole("button", { name: "Delete project" }).click();
  await page.getByLabel(`Type ${slug} to confirm`).fill(slug);
  await page
    .getByRole("alertdialog")
    .getByRole("button", { name: "Delete project" })
    .click();
  await expect(
    page.getByRole("heading", { name: "No projects yet" }),
  ).toBeVisible();
});

test("the light theme is remembered", async ({ account: { page } }) => {
  await page.goto("/settings/account");
  await expect(page.locator("html")).toHaveClass(/dark/);
  await page.getByRole("combobox", { name: "Theme" }).click();
  await page.getByRole("option", { name: "Light" }).click();
  await page.reload();
  await expect(page.locator("html")).toHaveClass(/light/);
  // The sidebar's button switches back in one click.
  await page.getByRole("button", { name: "Switch to dark theme" }).click();
  await expect(page.locator("html")).toHaveClass(/dark/);
});
