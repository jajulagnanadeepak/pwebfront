import { defineConfig, devices } from "@playwright/test";

// The tests use a running stack: docker compose up --build --detach
export default defineConfig({
  testDir: "./e2e",
  globalSetup: "./e2e/global-setup.ts",
  fullyParallel: true,
  workers: 2,
  forbidOnly: Boolean(process.env.CI),
  reporter: "list",
  use: {
    baseURL: process.env.PWEB_E2E_URL ?? "http://localhost:3000",
    trace: "retain-on-failure",
    // Set this to use an already installed Chrome instead of Playwright's download.
    launchOptions: { executablePath: process.env.PWEB_E2E_BROWSER },
  },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"] } },
    {
      name: "phone",
      use: { ...devices["Pixel 7"] },
      testMatch: /pages\.spec\.ts/,
    },
  ],
});
