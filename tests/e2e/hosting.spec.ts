import { createProject, expect, test } from "./account.js";

// A real build by the real worker, published by the real hosting agent, opened in the
// browser at its address through Traefik and Nginx. Needs the whole stack and the internet.
test("a build goes live at its address, is redeployed, rolled back and taken down", async ({
  account: { page },
  browser,
}) => {
  test.setTimeout(420_000);
  const { slug } = await createProject(page, "Hosted shop");
  const production = `http://${slug}.localhost`;

  await page.goto(`/projects/${slug}`);
  await expect(page.getByText("Not deployed yet")).toBeVisible();
  await page.getByRole("button", { name: "New deployment" }).click();
  await page.getByRole("button", { name: "Deploy" }).click();
  await expect(page).toHaveURL(/\/deployments\/[0-9a-f-]{36}$/);
  // The page refreshes by itself: built, unpacked, published, live.
  await expect(
    page.getByText("Live: visitors to the project's addresses"),
  ).toBeVisible({
    timeout: 240_000,
  });
  await expect(
    page.getByRole("link", {
      name: `https://${slug}--1.localhost`,
      exact: true,
    }),
  ).toBeVisible();

  await page.goto(`/projects/${slug}`);
  await expect(page.getByText("Live: deployment 1")).toBeVisible();
  await expect(
    page.getByRole("link", { name: production, exact: true }),
  ).toBeVisible();

  // The site itself, over the HTTP fallback and over HTTPS (the local CA is not trusted by
  // this browser, so certificate errors are ignored here; the certificate is tested in pytest).
  const site = await browser.newPage();
  await site.goto(production);
  await expect(site).toHaveTitle("My test page");
  await expect(site.locator("img").first()).toBeVisible();
  const secure = await browser.newContext({ ignoreHTTPSErrors: true });
  const securePage = await secure.newPage();
  await securePage.goto(`https://${slug}.localhost`);
  await expect(securePage).toHaveTitle("My test page");
  await secure.close();

  // Redeploy: a second build of the same commit goes live; the first stays for rollback.
  await page.getByRole("button", { name: "Redeploy" }).click();
  await expect(page.getByText("Live: deployment 2")).toBeVisible({
    timeout: 240_000,
  });
  await page.getByRole("button", { name: "Roll back" }).click();
  await page
    .getByRole("alertdialog")
    .getByRole("button", { name: "Roll back" })
    .click();
  await expect(page.getByText("Live: deployment 1")).toBeVisible();
  await expect(page.getByText(/Automatic publishing is paused/)).toBeVisible();
  await expect(page.getByText("Rolled back", { exact: true })).toBeVisible();
  await site.reload();
  await expect(site).toHaveTitle("My test page");

  // Deleting the project takes its address down within seconds.
  await page.goto(`/projects/${slug}/settings`);
  await page.getByRole("button", { name: "Delete project" }).click();
  await page.getByLabel(`Type ${slug} to confirm`).fill(slug);
  await page
    .getByRole("alertdialog")
    .getByRole("button", { name: "Delete project" })
    .click();
  await expect(
    page.getByRole("heading", { name: "No projects yet" }),
  ).toBeVisible();
  await expect(async () => {
    await site.goto(production);
    await expect(
      site.getByRole("heading", { name: "Nothing is served at this address" }),
    ).toBeVisible();
  }).toPass({ timeout: 20_000 });
  await site.close();
});
