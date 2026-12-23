"use client"

import { GitBranch, Lock } from "lucide-react"
import { usePathname, useRouter, useSearchParams } from "next/navigation"
import { Suspense, useEffect, useState } from "react"
import { toast } from "sonner"

import { Field } from "@/components/forms/field"
import { SimpleSelect } from "@/components/forms/simple-select"
import { Panel } from "@/components/states"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { errorMessage, type Detection, type GitHubRepository } from "@/lib/api"
import {
  useConnectGitHub,
  useDetect,
  useGitHubBranches,
  useGitHubRepositories,
  useGitHubStatus,
} from "@/lib/queries"

const REASONS: Record<string, string> = {
  denied: "GitHub sign-in was cancelled.",
  bad_state: "The GitHub sign-in expired or was started elsewhere. Try again.",
  github_denied: "GitHub did not accept the sign-in. Try again.",
  github_unavailable: "GitHub could not be reached. Try again shortly.",
  github_not_configured: "GitHub is not set up on this platform.",
}

/** Shows the outcome of returning from GitHub's sign-in page, then tidies the address. */
function useGitHubReturn() {
  const params = useSearchParams()
  const router = useRouter()
  const pathname = usePathname()
  const outcome = params.get("github")
  const reason = params.get("reason")
  useEffect(() => {
    if (!outcome) return
    if (outcome === "connected") toast.success("GitHub connected")
    else toast.error(REASONS[reason ?? ""] ?? "GitHub could not be connected.")
    router.replace(pathname)
  }, [outcome, reason, router, pathname])
}

function ReturnNotice() {
  useGitHubReturn()
  return null
}

/** Put on any page GitHub may send people back to. Reading the address needs Suspense. */
export function GitHubReturn() {
  return (
    <Suspense fallback={null}>
      <ReturnNotice />
    </Suspense>
  )
}

/** "owner/name" for a github.com address, or null. */
export function gitHubName(url: string): string | null {
  const match = /^https:\/\/github\.com\/([A-Za-z0-9-]+)\/([A-Za-z0-9._-]+?)(?:\.git)?\/?$/.exec(
    url.trim(),
  )
  return match ? `${match[1]}/${match[2]}` : null
}

export function ConnectGitHub({ next, children }: { next: string; children: string }) {
  const connect = useConnectGitHub()
  return (
    <Button
      type="button"
      variant="outline"
      disabled={connect.isPending}
      onClick={() => connect.mutate(next, { onError: (error) => toast.error(errorMessage(error)) })}
    >
      {children}
    </Button>
  )
}

/** Lists the repositories the GitHub App can read for this person, to pick one. */
export function GitHubImport({ onPick }: { onPick: (repo: GitHubRepository) => void }) {
  const status = useGitHubStatus()
  const [query, setQuery] = useState("")
  const connected = Boolean(status.data?.connected)
  const repositories = useGitHubRepositories(query.trim(), connected)

  if (!status.data?.configured) return null
  if (!connected) {
    return (
      <Panel className="flex flex-wrap items-center justify-between gap-3 p-4 text-sm">
        <p className="max-w-prose text-muted-foreground">
          Connect GitHub to pick from your repositories, private ones included. Public repositories
          also work by address, without connecting.
        </p>
        <ConnectGitHub next="/projects/new">Connect GitHub</ConnectGitHub>
      </Panel>
    )
  }
  const items = repositories.data?.items ?? []
  return (
    <Panel className="space-y-3 p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm">
          Import from GitHub as <strong className="font-medium">{status.data.login}</strong>
        </p>
        {status.data.install_url && (
          <a
            href={status.data.install_url}
            target="_blank"
            rel="noreferrer"
            className="text-sm link"
          >
            Choose which repositories the app can read
          </a>
        )}
      </div>
      <Input
        type="search"
        aria-label="Search your repositories"
        placeholder="Search your repositories"
        value={query}
        onChange={(event) => setQuery(event.target.value)}
      />
      {repositories.error ? (
        <p role="alert" className="text-sm text-destructive">
          {errorMessage(repositories.error)}
        </p>
      ) : (
        <ul
          className="max-h-64 divide-y overflow-auto rounded-md border"
          aria-busy={repositories.isFetching}
        >
          {items.map((repo) => (
            <li key={repo.id} className="flex items-center justify-between gap-3 px-3 py-2">
              <span className="min-w-0">
                <span className="flex items-center gap-1.5 truncate text-sm font-medium">
                  {repo.private && <Lock className="size-3.5" aria-label="Private" />}
                  {repo.full_name}
                </span>
                {repo.description && (
                  <span className="block truncate text-xs text-muted-foreground">
                    {repo.description}
                  </span>
                )}
              </span>
              <Button type="button" size="sm" variant="outline" onClick={() => onPick(repo)}>
                Use
              </Button>
            </li>
          ))}
          {!repositories.isFetching && items.length === 0 && (
            <li className="px-3 py-2 text-sm text-muted-foreground">
              {query ? "No repository matches." : "The app cannot read any repository yet."}
            </li>
          )}
        </ul>
      )}
    </Panel>
  )
}

function DetectionSummary({ detection }: { detection: Detection }) {
  return (
    <div role="status" aria-label="Detection preview" className="space-y-1 text-sm">
      <p>
        <strong className="font-medium">{detection.framework_label}</strong>
        {detection.package_manager && ` with ${detection.package_manager}`}, Node.js{" "}
        {detection.node_version}
      </p>
      {detection.unsupported ? (
        <p className="text-failure">{detection.unsupported}</p>
      ) : (
        <p className="font-mono text-xs text-muted-foreground">
          {[detection.install_command, detection.build_command].filter(Boolean).join(" && ") ||
            "No commands"}{" "}
          → {detection.output_directory}
        </p>
      )}
      {detection.warnings.map((warning) => (
        <p key={warning} className="text-xs">
          Warning: {warning}
        </p>
      ))}
    </div>
  )
}

/** Branches and a detection preview for a GitHub address, read through GitHub's API. */
export function RepositoryCheck({
  url,
  branch,
  rootDirectory,
  onBranch,
}: {
  url: string
  branch: string
  rootDirectory: string
  onBranch: (branch: string) => void
}) {
  const fullName = gitHubName(url)
  const [checked, setChecked] = useState<string | null>(null)
  const branches = useGitHubBranches(checked)
  const detect = useDetect()
  if (!fullName) return null

  function check() {
    setChecked(fullName)
    detect.mutate({ url, branch: branch || null, root_directory: rootDirectory || "." })
  }

  return (
    <div className="space-y-3 rounded-md border border-dashed p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-muted-foreground">
          Check the repository and preview what a build will detect. Nothing is cloned.
        </p>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={check}
          disabled={detect.isPending}
        >
          Check repository
        </Button>
      </div>
      {checked === fullName && branches.data && branches.data.length > 0 && (
        <Field label="Branch to deploy">
          {(control) => (
            <SimpleSelect
              {...control}
              value={branches.data.some((b) => b.name === branch) ? branch : ""}
              onChange={onBranch}
              placeholder="Choose a branch"
              options={branches.data.map((item) => ({ value: item.name, label: item.name }))}
            />
          )}
        </Field>
      )}
      {detect.error && (
        <p role="alert" className="text-sm text-destructive">
          {errorMessage(detect.error)}
        </p>
      )}
      {detect.data && checked === fullName && (
        <div className="flex gap-2">
          <GitBranch className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
          <DetectionSummary detection={detect.data} />
        </div>
      )}
    </div>
  )
}
