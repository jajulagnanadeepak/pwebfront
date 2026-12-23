import { randomUUID } from "node:crypto";

import { expect, test as base, type Page } from "@playwright/test";

export const PASSWORD = "correct horse battery";

/** Gives each test its own new account, already logged in, and deletes it afterwards. */
export const test = base.extend<{ account: { email: string; page: Page } }>({
  account: async ({ page }, use) => {
    const email = `e2e-${randomUUID()}@example.com`;
    const response = await page.request.post("/api/auth/signup", {
      data: { full_name: "Browser Test", email, password: PASSWORD },
    });
    expect(response.status()).toBe(201);
    await use({ email, page });
    // The test may have logged out, so log in again before cleaning up.
    await page.request.post("/api/auth/login", {
      data: { email, password: PASSWORD },
    });
    await page.request.post("/api/users/me/delete", {
      data: { password: PASSWORD },
    });
  },
});

/** A small public repository of plain HTML. Builds of it are real and take seconds. */
export const SAMPLE_REPOSITORY =
  "https://github.com/mdn/beginner-html-site-styled";

export async function createProject(page: Page, name = "Browser shop") {
  const response = await page.request.post("/api/projects", {
    data: { name, framework: "auto", repository: { url: SAMPLE_REPOSITORY } },
  });
  expect(response.status()).toBe(201);
  return (await response.json()) as { slug: string };
}

export { expect };
