import path from "node:path"
import type { NextConfig } from "next"

// The browser only ever talks to this origin. Next.js passes /api on to FastAPI, so the
// session cookie stays first-party and no CORS setup is needed. Rewrites are fixed at build
// time, which is why the Docker image takes this value as a build argument.
const api = process.env.PWEB_API_INTERNAL_URL ?? "http://localhost:8000"

// Everything the dashboard loads comes from its own origin. Next.js and the theme switcher
// write small inline scripts during hydration, so scripts allow 'unsafe-inline' (nonces would
// make every page dynamic); 'unsafe-eval' is only needed by the development server.
const CONTENT_SECURITY_POLICY = [
  "default-src 'self'",
  `script-src 'self' 'unsafe-inline'${process.env.NODE_ENV === "development" ? " 'unsafe-eval'" : ""}`,
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data: blob:",
  "font-src 'self' data:",
  "connect-src 'self'",
  "frame-ancestors 'none'",
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'self'",
].join("; ")

const config: NextConfig = {
  output: "standalone",
  outputFileTracingRoot: path.resolve(import.meta.dirname),
  turbopack: { root: path.resolve(import.meta.dirname) },
  poweredByHeader: false,
  rewrites: async () => [{ source: "/api/:path*", destination: `${api}/api/:path*` }],
  headers: async () => [
    {
      source: "/:path*",
      headers: [
        { key: "X-Content-Type-Options", value: "nosniff" },
        { key: "Referrer-Policy", value: "same-origin" },
        { key: "X-Frame-Options", value: "DENY" },
        { key: "Cross-Origin-Opener-Policy", value: "same-origin" },
        {
          key: "Permissions-Policy",
          value: "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
        },
        { key: "Content-Security-Policy", value: CONTENT_SECURITY_POLICY },
      ],
    },
  ],
}

export default config
