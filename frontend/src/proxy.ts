import { NextResponse, type NextRequest } from "next/server"

import { isProtected, loginPath, SESSION_COOKIE } from "@/lib/session"

/**
 * Headers that say who the visitor is. The API believes them from this proxy, so a browser
 * must not be able to choose them: they are removed from every /api request that passes
 * through the dashboard. (The gateway, Traefik, sets its own and drops untrusted ones.)
 */
const FORWARDING = ["x-forwarded-for", "x-real-ip", "forwarded"]

/** Send visitors without a session to the login page. The API does the real authorization. */
export function proxy(request: NextRequest) {
  const { pathname, search } = request.nextUrl
  if (pathname.startsWith("/api/")) {
    const headers = new Headers(request.headers)
    for (const name of FORWARDING) headers.delete(name)
    return NextResponse.next({ request: { headers } })
  }
  if (isProtected(pathname) && !request.cookies.has(SESSION_COOKIE)) {
    return NextResponse.redirect(new URL(loginPath(pathname + search), request.url))
  }
  return NextResponse.next()
}

export const config = {
  matcher: [
    "/api/:path*",
    "/dashboard/:path*",
    "/projects/:path*",
    "/deployments/:path*",
    "/analytics/:path*",
    "/monitoring/:path*",
    "/settings/:path*",
  ],
}
