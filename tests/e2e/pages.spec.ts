import AxeBuilder from "@axe-core/playwright";

import { createProject, expect, test } from "./account.js";

test("every page loads cleanly, fits the screen, and passes the accessibility scan", async ({
  account: { page },
}) => {
  test.setTimeout(120_000);
  const { slug } = await createProject(page);
  const queued = await page.request.post(`/api/projects/${slug}/deployments`, {
    data: {},
  });
  const { id } = (await queued.json()) as { id: string };

  const pages: [path: string, heading: string | RegExp][] = [
    ["/", "Your frontend, deployed on a machine you control"],
    ["/signup", "Create your account"],
    ["/login", "Log in"],
    ["/docs", "Documentation"],
    ["/dashboard", "Overview"],
    ["/projects", "Projects"],
    ["/projects/new", "New project"],
    [`/projects/${slug}`, "Browser shop"],
    [`/projects/${slug}/variables`, "Browser shop"],
    [`/projects/${slug}/domains`, "Browser shop"],
    [`/projects/${slug}/settings`, "Browser shop"],
    ["/deployments", "Deployments"],
    [`/deployments/${id}`, "Browser shop 1"],
    [`/deployments/${id}/logs`, "Build logs"],
    ["/analytics", "Analytics"],
    ["/settings/account", "Account settings"],
    ["/settings/platform", "Platform settings"],
  ];
  const problems: string[] = [];
  page.on("pageerror", (error) =>
    problems.push(`${page.url()}: ${error.message}`),
  );
  page.on("console", (message) => {
    if (message.type() === "error")
      problems.push(`${page.url()}: ${message.text()}`);
  });

  for (const [path, heading] of pages) {
    await page.goto(path);
    await expect(
      page.getByRole("heading", { level: 1, name: heading }),
    ).toBeVisible();
    await page.waitForLoadState("networkidle");
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth,
    );
    if (overflow > 0)
      problems.push(`${path}: ${overflow}px wider than the screen`);
    const { violations } = await new AxeBuilder({ page }).analyze();
    for (const violation of violations) {
      problems.push(`${path}: ${violation.id} ${violation.nodes[0]?.html}`);
    }
  }
  expect(problems).toEqual([]);
});

test("unknown addresses explain themselves", async ({ account: { page } }) => {
  await page.goto("/projects/does-not-exist");
  await expect(page.getByText("Project not found.")).toBeVisible();
  await page.goto("/no-such-page");
  await expect(
    page.getByText("There is no page at this address"),
  ).toBeVisible();
});
