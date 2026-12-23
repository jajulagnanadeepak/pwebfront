"use client"

import Link from "next/link"
import { useRouter } from "next/navigation"
import { useState, type FormEvent, type ReactNode } from "react"
import { toast } from "sonner"

import { EngineNotice } from "@/components/deployments/engine-notice"
import { Field } from "@/components/forms/field"
import { ENVIRONMENTS, SimpleSelect } from "@/components/forms/simple-select"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { ApiError, errorMessage, type Environment, type Project } from "@/lib/api"
import { useQueueDeployment } from "@/lib/queries"

function DeploymentForm({ projects, initial }: { projects: Project[]; initial: string }) {
  const [slug, setSlug] = useState(initial)
  const [environment, setEnvironment] = useState<Environment>("production")
  const [branch, setBranch] = useState("")
  const queue = useQueueDeployment()
  const router = useRouter()
  const project = projects.find((item) => item.slug === slug)

  function submit(event: FormEvent) {
    event.preventDefault()
    queue.mutate(
      { slug, environment, branch: branch.trim() || null },
      {
        onSuccess: (deployment) => {
          toast.success(`Deployment ${deployment.number} queued`)
          router.push(`/deployments/${deployment.id}`)
        },
      },
    )
  }

  const branchError = queue.error instanceof ApiError ? queue.error.fields.branch : undefined
  return (
    <form onSubmit={submit} className="space-y-5">
      <EngineNotice />
      {projects.length > 1 && (
        <Field label="Project">
          {(control) => (
            <SimpleSelect
              {...control}
              value={slug}
              onChange={setSlug}
              options={projects.map((item) => ({
                value: item.slug,
                label: item.repository ? item.name : `${item.name} (no repository)`,
                disabled: !item.repository,
              }))}
            />
          )}
        </Field>
      )}
      <Field label="Environment">
        {(control) => (
          <SimpleSelect
            {...control}
            value={environment}
            onChange={(value) => setEnvironment(value as Environment)}
            options={ENVIRONMENTS}
          />
        )}
      </Field>
      <Field
        label="Branch"
        hint="Leave this empty to use the project's default branch."
        error={branchError}
      >
        {(control) => (
          <Input
            {...control}
            value={branch}
            placeholder={project?.repository?.default_branch}
            autoComplete="off"
            onChange={(event) => setBranch(event.target.value)}
          />
        )}
      </Field>
      {queue.error && !branchError && (
        <p role="alert" className="text-sm text-destructive">
          {errorMessage(queue.error)}
        </p>
      )}
      <DialogFooter>
        <Button type="submit" disabled={queue.isPending}>
          Deploy
        </Button>
      </DialogFooter>
    </form>
  )
}

export function NewDeploymentDialog({
  projects,
  children,
}: {
  projects: Project[]
  children: ReactNode
}) {
  const ready = projects.find((project) => project.repository && !project.is_fixture)
  const initial = ready ?? projects.find((project) => project.repository)
  return (
    <Dialog>
      <DialogTrigger asChild>{children}</DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>New deployment</DialogTitle>
          <DialogDescription>
            {projects.length === 1 ? `Deploy ${projects[0]!.name}.` : "Choose what to deploy."}
          </DialogDescription>
        </DialogHeader>
        {initial ? (
          <DeploymentForm projects={projects} initial={initial.slug} />
        ) : projects[0] ? (
          <div className="space-y-4 text-sm">
            <p>A deployment needs source code. Connect a repository first.</p>
            <Button asChild>
              <Link href={`/projects/${projects[0].slug}/settings`}>Connect a repository</Link>
            </Button>
          </div>
        ) : (
          <div className="space-y-4 text-sm">
            <p>You have no projects to deploy yet.</p>
            <Button asChild>
              <Link href="/projects/new">Create a project</Link>
            </Button>
          </div>
        )}
      </DialogContent>
    </Dialog>
  )
}
