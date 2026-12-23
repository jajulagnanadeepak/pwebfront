import type { FullConfig } from "@playwright/test";

/**
 * Wait until the stack says every part works, then load the main routes once, so the first
 * test does not race a stack that has just started (cold API workers and page bundles).
 */
export default async function globalSetup(config: FullConfig) {
  const base =
    config.projects[0]?.use.baseURL ??
    process.env.PWEB_E2E_URL ??
    "http://localhost:3000";
  const deadline = Date.now() + 180_000;
  let last = "no answer";
  while (Date.now() < deadline) {
    try {
      const response = await fetch(`${base}/api/health`);
      const health = (await response.json()) as { status: string };
      last = health.status;
      if (health.status === "ok") break;
    } catch (error) {
      last = String(error);
    }
    await new Promise((resolve) => setTimeout(resolve, 2000));
  }
  if (last !== "ok") throw new Error(`The stack is not healthy: ${last}`);
  for (const path of [
    "/login",
    "/signup",
    "/dashboard",
    "/api/platform/info",
    "/docs",
  ]) {
    await fetch(`${base}${path}`).catch(() => undefined);
  }
}
