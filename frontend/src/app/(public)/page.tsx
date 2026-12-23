import { CircleCheck, CircleDashed } from "lucide-react"
import Link from "next/link"

import { HeroTrace } from "@/components/hero-trace"
import { Button } from "@/components/ui/button"

const NOW = [
  "Accounts, with an administrator for the platform",
  "GitHub sign-in, with private repositories read by short-lived tokens",
  "Framework detection for Vite, React, Vue, Angular, Svelte, Next.js exports and plain HTML",
  "Builds in locked-down containers with memory, CPU, disk and time limits",
  "Live build logs, with secrets removed before they are stored",
  "Hosting at https://<project>.localhost, with an address for every deployment",
  "Atomic switching and one-click rollback; a failed build never replaces the site",
  "Deploys on every push through GitHub webhooks",
  "Environment variables, encrypted before they are stored",
  "Domain ownership checks through DNS",
]

const NEXT = ["Public domains with automatic HTTPS certificates (ACME)", "Visitor numbers"]

const PARTS = [
  ["Next.js", "The dashboard. It is the only part your browser talks to."],
  ["FastAPI", "Checks every request and holds the encryption key."],
  ["PostgreSQL", "Stores projects, history and encrypted values on your disk."],
  ["Traefik and Nginx", "Route addresses and serve files. Neither can control Docker."],
]

export default function LandingPage() {
  return (
    <>
      <div className="mx-auto max-w-6xl px-4 pt-16 sm:px-8 sm:pt-24">
        <h1 className="max-w-4xl text-4xl leading-[1.08] tracking-tight sm:text-6xl">
          Your frontend, deployed on a machine you control
        </h1>
        <p className="mt-6 max-w-2xl text-lg text-muted-foreground">
          PWeb Deployment keeps the projects, settings and build history of your frontend apps in
          one place. It is made of free, open source parts and runs in Docker on your own computer.
        </p>
        <div className="mt-8 flex flex-wrap gap-3">
          <Button size="lg" asChild>
            <Link href="/signup">Create an account</Link>
          </Button>
          <Button size="lg" variant="outline" asChild>
            <Link href="/docs">Read the documentation</Link>
          </Button>
        </div>
        <div className="mt-16 sm:mt-20">
          <HeroTrace />
        </div>
      </div>

      <section className="mx-auto max-w-6xl px-4 py-20 sm:px-8 sm:py-28">
        <h2 className="text-2xl sm:text-3xl">What works, and what is next</h2>
        <p className="mt-3 max-w-prose text-muted-foreground">
          This is the third phase. Builds run for real and are served on this computer; public
          domains with their own certificates come next.
        </p>
        <div className="mt-10 grid gap-10 md:grid-cols-[3fr_2fr] md:gap-16">
          <div>
            <h3 className="text-lg">Ready now</h3>
            <ul className="mt-4 divide-y border-y">
              {NOW.map((item) => (
                <li key={item} className="flex gap-3 py-3.5">
                  <CircleCheck className="mt-0.5 size-5 shrink-0 text-success" aria-hidden="true" />
                  {item}
                </li>
              ))}
            </ul>
          </div>
          <div>
            <h3 className="text-lg">Next</h3>
            <ul className="mt-4 divide-y border-y text-muted-foreground">
              {NEXT.map((item) => (
                <li key={item} className="flex gap-3 py-3.5">
                  <CircleDashed className="mt-0.5 size-5 shrink-0" aria-hidden="true" />
                  {item}
                </li>
              ))}
            </ul>
          </div>
        </div>
      </section>

      <section className="border-y bg-surface">
        <div className="mx-auto grid max-w-6xl gap-10 px-4 py-20 sm:px-8 md:grid-cols-[2fr_3fr] md:gap-16">
          <div>
            <h2 className="text-2xl sm:text-3xl">Every part is one you can inspect</h2>
            <p className="mt-3 text-muted-foreground">
              Your code and secrets never pass through a hosted service.
            </p>
          </div>
          <dl className="divide-y border-y">
            {PARTS.map(([name, role]) => (
              <div key={name} className="grid gap-1 py-4 sm:grid-cols-[11rem_1fr] sm:gap-4">
                <dt className="font-medium">{name}</dt>
                <dd className="text-muted-foreground">{role}</dd>
              </div>
            ))}
          </dl>
        </div>
      </section>

      <footer className="mx-auto flex max-w-6xl flex-wrap justify-between gap-4 px-4 py-10 text-sm text-muted-foreground sm:px-8">
        <span>PWeb Deployment</span>
        <Link href="/docs" className="link">
          Documentation
        </Link>
      </footer>
    </>
  )
}
