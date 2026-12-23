import type { Metadata } from "next"
import Link from "next/link"
import type { ReactNode } from "react"

export const metadata: Metadata = { title: "Documentation" }

const Command = ({ children }: { children: string }) => (
  <pre
    tabIndex={0}
    className="overflow-x-auto rounded-md border bg-surface p-4 font-mono text-xs leading-6"
  >
    {children}
  </pre>
)

const C = ({ children }: { children: ReactNode }) => (
  <code className="rounded bg-muted px-1.5 py-0.5 font-mono text-[0.85em]">{children}</code>
)

const SECTIONS: { id: string; title: string; body: ReactNode }[] = [
  {
    id: "start",
    title: "Start the platform",
    body: (
      <>
        <p>
          You need Docker Desktop. In PowerShell, open the project folder and run one command. It
          starts Docker Desktop if needed, creates the settings file the first time, checks the
          ports, starts every service and waits until all of them are healthy.
        </p>
        <Command>{"powershell -ExecutionPolicy Bypass -File scripts\\start.ps1"}</Command>
        <p>
          Add <C>-Open</C> to open the dashboard, or <C>-TrustCertificate</C> to trust the local
          HTTPS authority. <C>scripts\\stop.ps1</C> stops everything and keeps your data.
        </p>
        <p>
          Then open <C>http://localhost:3000</C> and create an account. The first account becomes
          the administrator.
        </p>
      </>
    ),
  },
  {
    id: "projects",
    title: "Projects and repositories",
    body: (
      <>
        <p>
          A project joins one Git repository to its build settings. Its address comes from the name
          you first give it, and stays the same if you rename the project.
        </p>
        <p>
          Repository URLs must use HTTPS and must not contain a token. If the app is in a subfolder,
          set <strong>App folder</strong> to that path, for example <C>apps/web</C>.
        </p>
      </>
    ),
  },
  {
    id: "build-settings",
    title: "Build settings",
    body: (
      <>
        <p>
          Choosing a framework fills in the usual commands and output folder. Change them if your
          project differs. The output folder is where the build leaves its files.
        </p>
        <p>
          Only sites that build to static files are supported. For Next.js, that means setting{" "}
          <C>output: &quot;export&quot;</C>.
        </p>
      </>
    ),
  },
  {
    id: "deployments",
    title: "Deployments",
    body: (
      <>
        <p>
          A build worker picks up each deployment within seconds, clones the commit, detects the
          framework, installs, builds and stores the output. Every step runs in its own container
          with no privileges and fixed limits; the build command runs without network access. Each
          project can have one queued deployment per environment, and you can cancel or stop one at
          any time. A successful production build goes live at{" "}
          <code>https://&lt;project&gt;.localhost</code> within seconds, and keeps its own address
          for rollback.
        </p>
        <dl className="divide-y border-y">
          {[
            ["Queued", "Saved, and waiting for a build worker."],
            ["Cloning", "Fetching the commit from the repository."],
            ["Installing", "Installing dependencies, with network access."],
            ["Building", "Running the build command, without network access."],
            ["Packaging", "Checking the output and storing it as an artifact."],
            ["Ready", "The artifact is stored, with its checksum, ready to host."],
            ["Failed", "A step failed. The deployment page and the log say why."],
            ["Cancelled", "Taken out of the queue, or stopped while building."],
          ].map(([term, text]) => (
            <div key={term} className="grid gap-1 py-3 sm:grid-cols-[8rem_1fr]">
              <dt className="font-medium">{term}</dt>
              <dd>{text}</dd>
            </div>
          ))}
        </dl>
      </>
    ),
  },
  {
    id: "variables",
    title: "Environment variables",
    body: (
      <>
        <p>
          Values are encrypted with AES-256-GCM before they reach the database. No page or API
          response returns a stored value, so keep your own copy. To change one, replace it.
        </p>
        <p>
          A frontend build copies the variables it uses into files that every visitor can download.
          Encryption protects them on this platform, but not in the published site.
        </p>
      </>
    ),
  },
  {
    id: "domains",
    title: "Domains",
    body: (
      <p>
        Add a domain to get a TXT record, create that record where you manage the domain, then use{" "}
        <strong>Check DNS</strong>. Only one project can hold a verified domain. Verification proves
        ownership. Once verified, the domain serves the live deployment as soon as its DNS points at
        the platform.
      </p>
    ),
  },
  {
    id: "commands",
    title: "Maintenance commands",
    body: (
      <>
        <p>Run these in the project folder while the platform is running.</p>
        <p>Set a new password for an account, or make an account an administrator again:</p>
        <Command>
          {
            "docker compose exec backend python -m app.cli reset-password --email you@example.com\ndocker compose exec backend python -m app.cli set-role --email you@example.com --role admin"
          }
        </Command>
        <p>
          Deploy the latest commit of a repository on this computer, without GitHub. Only committed
          work is sent:
        </p>
        <Command>
          {
            "powershell -ExecutionPolicy Bypass -File scripts\\deploy-local.ps1 -Project my-shop -Path C:\\code\\my-shop"
          }
        </Command>
        <p>
          Add sample projects to look around with, or remove them. They are marked as sample data
          everywhere:
        </p>
        <Command>
          {
            "docker compose exec backend python -m app.cli seed --email you@example.com\ndocker compose exec backend python -m app.cli unseed --email you@example.com"
          }
        </Command>
        <p>
          Re-encrypt all variables after you put a new key in <C>PWEB_ENCRYPTION_KEY</C> and move
          the old one to <C>PWEB_ENCRYPTION_KEYS_PREVIOUS</C>:
        </p>
        <Command>{"docker compose exec backend python -m app.cli rotate-keys"}</Command>
      </>
    ),
  },
  {
    id: "monitoring",
    title: "Health and monitoring",
    body: (
      <>
        <p>
          The dot at the bottom of the sidebar shows whether every part of the platform works.
          Administrators open the <strong>Monitoring</strong> page from it: the health of the
          database, build worker, hosting agent, queue, gateway and site server; build results,
          build times and failures by step; and each container&apos;s state, CPU and memory.
        </p>
        <p>
          <C>/api/health</C> answers anyone with the status of each part. <C>/api/metrics</C> is in
          Prometheus format for administrators, or for a scraper with the token in{" "}
          <C>PWEB_METRICS_TOKEN</C>. The audit trail in Platform settings records every change.
        </p>
      </>
    ),
  },
  {
    id: "keyboard",
    title: "Keyboard",
    body: (
      <p>
        Press <C>Ctrl K</C> (<C>⌘K</C> on a Mac) anywhere in the dashboard to jump to a page or a
        project, or to switch the theme. Use the arrow keys and Enter. Every page starts with a link
        that skips to its content.
      </p>
    ),
  },
  {
    id: "api",
    title: "API",
    body: (
      <p>
        The dashboard uses the same API that you can call. Outside production mode, the{" "}
        <a href="/api/docs" className="link">
          API reference
        </a>{" "}
        lists every endpoint and lets you try them with your current login.
      </p>
    ),
  },
]

export default function DocsPage() {
  return (
    <div className="mx-auto grid max-w-6xl gap-12 px-4 py-12 sm:px-8 lg:grid-cols-[14rem_minmax(0,1fr)]">
      <nav aria-label="On this page" className="self-start lg:sticky lg:top-24">
        <ul className="space-y-1 text-sm">
          {SECTIONS.map(({ id, title }) => (
            <li key={id}>
              <a href={`#${id}`} className="block py-1 text-muted-foreground hover:text-foreground">
                {title}
              </a>
            </li>
          ))}
        </ul>
      </nav>
      <article className="max-w-prose min-w-0 space-y-14">
        <header className="space-y-3">
          <h1 className="text-3xl">Documentation</h1>
          <p className="text-muted-foreground">
            How to run PWeb Deployment and use what is ready today. Go straight to{" "}
            <Link href="/dashboard" className="link">
              your dashboard
            </Link>{" "}
            if it is already running.
          </p>
        </header>
        {SECTIONS.map(({ id, title, body }) => (
          <section key={id} id={id} className="space-y-4 leading-7">
            <h2 className="text-xl">{title}</h2>
            {body}
          </section>
        ))}
      </article>
    </div>
  )
}
