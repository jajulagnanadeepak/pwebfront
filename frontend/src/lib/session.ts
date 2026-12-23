export const SESSION_COOKIE = "pweb_session"

const PROTECTED = [
  "/dashboard",
  "/projects",
  "/deployments",
  "/analytics",
  "/monitoring",
  "/settings",
]

export const isProtected = (path: string) =>
  PROTECTED.some((prefix) => path === prefix || path.startsWith(`${prefix}/`))

/** Only follow `next` to a page of this app, never to another site. */
export function safeNext(next: string | null): string {
  if (!next) return "/dashboard"
  try {
    const url = new URL(next, "http://pweb.invalid")
    if (url.origin === "http://pweb.invalid" && isProtected(url.pathname)) {
      return url.pathname + url.search
    }
  } catch {
    // Not a usable URL, so fall through to the dashboard.
  }
  return "/dashboard"
}

export function loginPath(from: string): string {
  const path = from.split("?")[0]!
  return isProtected(path) && from !== "/dashboard"
    ? `/login?next=${encodeURIComponent(from)}`
    : "/login"
}
