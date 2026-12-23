import { spawnSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

import { expect, test } from "@playwright/test";

import { PASSWORD } from "./account.js";

// The whole product, for real: a person signs up in the browser, imports a public React app
// from GitHub, configures its build, deploys it, watches the log live, opens the site, makes
// a new commit and deploys it, rolls back, and checks the site still works.
//
// "Push a new commit" happens in a local clone: the commit is real, and scripts/deploy-local
// sends it to the worker exactly as a push would be built (GitHub cannot reach this computer
// to deliver a webhook, and this test must not write to anyone's GitHub account).
//
// Needs the running stack, Docker, git and the internet. Takes several minutes.
const REPOSITORY = "https://github.com/mdn/todo-react";
const ROOT = path.resolve(import.meta.dirname, "..", "..");
const NEW_TITLE = "TodoMatic, deployed by PWeb";

function run(command: string, args: string[], cwd: string, timeout = 120_000) {
  const result = spawnSync(command, args, { cwd, encoding: "utf8", timeout });
  if (result.status !== 0) {
    throw new Error(
      `${command} ${args.join(" ")} failed (${result.status}):\n${result.stdout}\n${result.stderr}`,
    );
  }
  return result.stdout;
}

test("sign up, configure, deploy, watch, visit, commit, redeploy, roll back", async ({
  page,
  browser,
}) => {
  test.setTimeout(25 * 60_000);
  const email = `workflow-${randomUUID()}@example.com`;
  const clone = mkdtempSync(path.join(tmpdir(), "pweb-workflow-"));
  try {
    // 1. Register.
    await page.goto("/signup");
    await page.getByLabel("Name").fill("Workflow Test");
    await page.getByLabel("Email").fill(email);
    await page.getByLabel("Password").fill(PASSWORD);
    await page.getByRole("button", { name: "Create account" }).click();
    await expect(page).toHaveURL(/\/dashboard$/, { timeout: 15_000 });

    // 2. GitHub: this platform has no GitHub App (it needs the owner's GitHub account to
    // create one), so the account page says that public repositories work without it.
    await page.goto("/settings/account");
    await expect(
      page.getByText(/only public repositories can be deployed/),
    ).toBeVisible();

    // 3. Select a real repository; the platform reads it from GitHub and detects Vite.
    await page.goto("/projects/new");
    const name = `Workflow ${randomUUID().slice(0, 6)}`;
    await page.getByLabel("Project name").fill(name);
    await page.getByLabel("Repository URL").fill(REPOSITORY);
    await page.getByRole("button", { name: "Check repository" }).click();
    const preview = page.getByRole("status", { name: "Detection preview" });
    await expect(preview).toContainText("Vite", { timeout: 30_000 });
    await expect(preview).toContainText("yarn");

    // 4. Configure the build: the app's Vite config points its assets at GitHub Pages, so
    // the build command sets the base to this site instead.
    await page.getByLabel("Build command").fill("yarn build --base=/");
    await page.getByRole("button", { name: "Create project" }).click();
    // The project's own page, not /projects/new, which the pattern would match too.
    await expect(page).toHaveURL(/\/projects\/(?!new$)[a-z0-9-]+$/);
    const slug = new URL(page.url()).pathname.split("/").at(-1)!;

    // 5. Deploy.
    await page.getByRole("button", { name: "New deployment" }).click();
    await page.getByRole("button", { name: "Deploy" }).click();
    await expect(page).toHaveURL(/\/deployments\/[0-9a-f-]{36}$/);

    // 6. Watch the build log live: it connects, and lines keep arriving while it builds.
    // The link reads "Live logs" while the build runs and "Build logs" before and after.
    await page.getByRole("link", { name: /^(Live|Build) logs$/ }).click();
    const log = page.getByRole("log", { name: "Build log" });
    await expect(
      page.getByRole("status").filter({ hasText: /^Live$/ }),
    ).toBeVisible({
      timeout: 120_000,
    });
    await expect(log).toContainText("yarn install", { timeout: 240_000 });
    const early = await log.locator(":scope > div").count();
    await expect(log).toContainText("vite build", { timeout: 300_000 });
    expect(await log.locator(":scope > div").count()).toBeGreaterThan(early);
    await expect(log).toContainText(/Finished in .*: ready\./, {
      timeout: 300_000,
    });

    // 7. Open the generated website at its address, and check every file came from it.
    await page.goto(`/projects/${slug}`);
    await expect(page.getByText("Live: deployment 1")).toBeVisible({
      timeout: 120_000,
    });
    const site = await browser.newPage();
    const hosts = new Set<string>();
    site.on("request", (request) => hosts.add(new URL(request.url()).host));
    await site.goto(`http://${slug}.localhost`);
    await expect(site).toHaveTitle("TodoMatic");
    await expect(site.getByRole("heading", { level: 1 })).toHaveText(
      "TodoMatic",
    );
    expect([...hosts]).toEqual([`${slug}.localhost`]);

    // 8. Make a new commit, in a clone of the same repository.
    run("git", ["clone", "--quiet", REPOSITORY, clone], ROOT);
    const app = path.join(clone, "src", "App.jsx");
    writeFileSync(
      app,
      readFileSync(app, "utf8").replace(
        "<h1>TodoMatic</h1>",
        `<h1>${NEW_TITLE}</h1>`,
      ),
    );
    const html = path.join(clone, "index.html");
    writeFileSync(
      html,
      readFileSync(html, "utf8").replace(
        "<title>TodoMatic</title>",
        `<title>${NEW_TITLE}</title>`,
      ),
    );
    const identity = [
      "-c",
      "user.name=Workflow Test",
      "-c",
      "user.email=workflow@example.com",
    ];
    run(
      "git",
      [...identity, "commit", "--quiet", "-am", "Say who deployed it"],
      clone,
    );

    // 9. Redeploy with the new commit.
    const deploy =
      process.platform === "win32"
        ? run(
            "powershell",
            [
              "-NoProfile",
              "-ExecutionPolicy",
              "Bypass",
              "-File",
              path.join(ROOT, "scripts", "deploy-local.ps1"),
              "-Project",
              slug,
              "-Path",
              clone,
            ],
            ROOT,
            900_000,
          )
        : run(
            "sh",
            [path.join(ROOT, "scripts", "deploy-local.sh"), slug, clone],
            ROOT,
            900_000,
          );
    expect(deploy).toContain("Finished: ready");
    await page.goto(`/projects/${slug}`);
    await expect(page.getByText("Live: deployment 2")).toBeVisible({
      timeout: 120_000,
    });
    await site.reload();
    await expect(site).toHaveTitle(NEW_TITLE);
    await expect(site.getByRole("heading", { level: 1 })).toHaveText(NEW_TITLE);

    // 10. Roll back to the previous successful deployment.
    await page.getByRole("button", { name: "Roll back" }).click();
    await page
      .getByRole("alertdialog")
      .getByRole("button", { name: "Roll back" })
      .click();
    await expect(page.getByText("Live: deployment 1")).toBeVisible({
      timeout: 30_000,
    });
    await expect(
      page.getByText(/Automatic publishing is paused/),
    ).toBeVisible();

    // 11. The website still works: the first version, and its app runs.
    await site.reload();
    await expect(site).toHaveTitle("TodoMatic");
    await site.getByRole("textbox").first().fill("Check the rollback");
    await site.getByRole("button", { name: "Add" }).click();
    await expect(
      site.getByRole("checkbox", { name: "Check the rollback" }),
    ).toBeVisible();
    // The new commit stays at its own address, ready to go live again.
    await site.goto(`http://${slug}--2.localhost`);
    await expect(site).toHaveTitle(NEW_TITLE);
    await site.close();
  } finally {
    rmSync(clone, { recursive: true, force: true });
    await page.request.post("/api/auth/login", {
      data: { email, password: PASSWORD },
    });
    await page.request.post("/api/users/me/delete", {
      data: { password: PASSWORD },
    });
  }
});
