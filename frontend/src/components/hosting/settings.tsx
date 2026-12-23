"use client"

import { zodResolver } from "@hookform/resolvers/zod"
import { useState } from "react"
import { useForm } from "react-hook-form"
import { toast } from "sonner"

import { CopyButton } from "@/components/copy-button"
import { Code } from "@/components/details"
import { Confirm } from "@/components/forms/confirm"
import { showFormError } from "@/components/forms/field"
import { SiteAddress } from "@/components/hosting/site-address"
import { TextField } from "@/components/projects/fields"
import { EmptyState, Panel, QueryView } from "@/components/states"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { errorMessage, type Hosting, type Project, type WebhookSecret } from "@/lib/api"
import {
  useCreateWebhookSecret,
  useHosting,
  useRemoveWebhookSecret,
  useUpdateHosting,
} from "@/lib/queries"
import { subdomainSchema, type SubdomainForm } from "@/lib/schemas"

function Toggle({
  id,
  label,
  hint,
  checked,
  disabled,
  onChange,
}: {
  id: string
  label: string
  hint: string
  checked: boolean
  disabled?: boolean
  onChange: (checked: boolean) => void
}) {
  return (
    <div className="flex items-start gap-3">
      <input
        id={id}
        type="checkbox"
        className="mt-1 size-4 accent-[var(--color-link)]"
        checked={checked}
        disabled={disabled}
        aria-describedby={`${id}-hint`}
        onChange={(event) => onChange(event.target.checked)}
      />
      <div className="space-y-1">
        <label htmlFor={id} className="text-sm font-medium">
          {label}
        </label>
        <p id={`${id}-hint`} className="text-sm text-muted-foreground">
          {hint}
        </p>
      </div>
    </div>
  )
}

/** Automatic publishing and the single-page-app fallback. */
export function PublishingSettings({ project }: { project: Project }) {
  const update = useUpdateHosting(project.slug)

  function change(body: { auto_publish?: boolean; spa_fallback?: boolean }, done: string) {
    update.mutate(body, {
      onSuccess: () => toast.success(done),
      onError: (error) => toast.error(errorMessage(error)),
    })
  }

  return (
    <Panel className="space-y-5 p-5 sm:p-6">
      <Toggle
        id="auto-publish"
        label="Publish successful production builds automatically"
        hint="A build goes live as soon as it succeeds, unless a newer one is already live. A failed build never replaces the site. Rolling back turns this off, so a push does not undo the rollback."
        checked={project.auto_publish}
        disabled={update.isPending}
        onChange={(auto_publish) =>
          change(
            { auto_publish },
            auto_publish ? "Automatic publishing on" : "Automatic publishing paused",
          )
        }
      />
      <Toggle
        id="spa-fallback"
        label="Single-page app: answer unknown paths with index.html"
        hint="For apps with client-side routing (React Router, Vue Router). Off, unknown paths get the site's 404.html, or the platform's not-found page."
        checked={project.spa_fallback}
        disabled={update.isPending}
        onChange={(spa_fallback) =>
          change(
            { spa_fallback },
            spa_fallback ? "Single-page app fallback on" : "Single-page app fallback off",
          )
        }
      />
    </Panel>
  )
}

function SecretDialog({ secret, onClose }: { secret: WebhookSecret | null; onClose: () => void }) {
  return (
    <Dialog open={secret !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Add this webhook on GitHub</DialogTitle>
          <DialogDescription>
            The secret is shown once. Copy it now; if you lose it, make a new one.
          </DialogDescription>
        </DialogHeader>
        {secret && (
          <dl className="space-y-3 text-sm">
            {(
              [
                ["Payload URL", secret.url],
                ["Content type", secret.content_type],
                ["Secret", secret.secret],
                ["Events", "Just the push event"],
              ] as const
            ).map(([label, value]) => (
              <div key={label} className="space-y-1">
                <dt className="text-muted-foreground">{label}</dt>
                <dd className="flex items-center justify-between gap-2 rounded-md border px-3 py-1.5">
                  <Code>{value}</Code>
                  {label !== "Events" && (
                    <CopyButton text={value} label={`Copy ${label.toLowerCase()}`} />
                  )}
                </dd>
              </div>
            ))}
          </dl>
        )}
        <DialogFooter>
          <Button onClick={onClose}>I saved it</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function AutoDeploy({ project, hosting }: { project: Project; hosting: Hosting }) {
  const update = useUpdateHosting(project.slug)
  const create = useCreateWebhookSecret(project.slug)
  const remove = useRemoveWebhookSecret(project.slug)
  const [secret, setSecret] = useState<WebhookSecret | null>(null)
  const { webhook } = hosting

  if (!project.repository) {
    return (
      <EmptyState title="No repository">
        Connect a GitHub repository above to deploy on every push.
      </EmptyState>
    )
  }
  const github = project.repository.provider === "github"

  return (
    <Panel className="space-y-5 p-5 sm:p-6">
      <Toggle
        id="auto-deploy"
        label={`Deploy when ${webhook.branch ?? "the default branch"} receives a push`}
        hint="GitHub tells the platform about each push through a webhook. The build is checked like any other, and only a successful one goes live."
        checked={webhook.enabled}
        disabled={update.isPending || !github}
        onChange={(auto_deploy) =>
          update.mutate(
            { auto_deploy },
            {
              onSuccess: () =>
                toast.success(auto_deploy ? "Deploy on push on" : "Deploy on push off"),
              onError: (error) => toast.error(errorMessage(error)),
            },
          )
        }
      />
      {!github && (
        <p className="text-sm text-muted-foreground">
          Webhooks are supported for GitHub repositories.
        </p>
      )}
      <div className="space-y-2 text-sm">
        <p>
          {webhook.has_secret
            ? "A repository webhook secret is set."
            : webhook.app_webhooks
              ? "The platform's GitHub App sends pushes already. A repository webhook is only needed without it."
              : "Create a secret, then add a webhook in the repository's settings on GitHub."}
        </p>
        <p className="flex flex-wrap items-center gap-1 text-muted-foreground">
          Payload URL: <Code>{webhook.url}</Code>
          <CopyButton text={webhook.url} label="Copy payload URL" />
        </p>
        {webhook.url.includes("localhost") && (
          <p className="text-muted-foreground">
            GitHub cannot reach localhost. To receive real pushes, publish the platform at a public
            address or forward the webhook with a tunnel; see the hosting guide.
          </p>
        )}
      </div>
      <div className="flex flex-wrap gap-2">
        <Button
          variant={webhook.has_secret ? "outline" : "default"}
          disabled={create.isPending || !github}
          onClick={() =>
            create
              .mutateAsync(undefined)
              .then(setSecret, (error: unknown) => toast.error(errorMessage(error)))
          }
        >
          {webhook.has_secret ? "Replace secret" : "Create webhook secret"}
        </Button>
        {webhook.has_secret && (
          <Confirm
            trigger={<Button variant="outline">Remove secret</Button>}
            title="Remove the webhook secret?"
            description="Deliveries signed with it are refused from now on."
            action="Remove secret"
            onConfirm={async () => {
              await remove.mutateAsync(undefined)
              toast.success("Webhook secret removed")
            }}
          />
        )}
      </div>
      <SecretDialog secret={secret} onClose={() => setSecret(null)} />
    </Panel>
  )
}

export function AutoDeploySettings({ project }: { project: Project }) {
  return (
    <QueryView query={useHosting(project.slug)}>
      {(hosting) => <AutoDeploy project={project} hosting={hosting} />}
    </QueryView>
  )
}

/** The project's address: <subdomain>.<sites domain>. */
export function SubdomainSettings({ project, hosting }: { project: Project; hosting: Hosting }) {
  const update = useUpdateHosting(project.slug)
  const domain = hosting.production_hostname.slice(hosting.subdomain.length + 1)
  const form = useForm<SubdomainForm>({
    resolver: zodResolver(subdomainSchema),
    defaultValues: { subdomain: hosting.subdomain },
  })

  async function submit({ subdomain }: SubdomainForm) {
    try {
      const saved = await update.mutateAsync({ subdomain })
      form.reset({ subdomain: saved.subdomain })
      toast.success(`Now served at ${saved.production_hostname}`)
    } catch (error) {
      showFormError(form, error)
    }
  }

  return (
    <Panel className="space-y-4 p-5 sm:p-6">
      <SiteAddress url={hosting.production_url} />
      <form onSubmit={form.handleSubmit(submit)} noValidate className="max-w-md space-y-4">
        <TextField
          form={form}
          name="subdomain"
          label="Subdomain"
          autoComplete="off"
          hint={`The address becomes <subdomain>.${domain}. The old one stops serving within seconds.`}
        />
        <Button type="submit" disabled={update.isPending || !form.formState.isDirty}>
          Change address
        </Button>
      </form>
    </Panel>
  )
}

const KIND = { production: "Production", domain: "Your domain", deployment: "Deployment" } as const

/** Every hostname the gateway sends to this project, and the deployment each one serves. */
export function RoutesList({ hosting }: { hosting: Hosting }) {
  if (!hosting.routes.length) {
    return (
      <EmptyState title="Nothing is served yet">
        Routes appear here when a deployment is published.
      </EmptyState>
    )
  }
  return (
    <Panel>
      <ul className="divide-y text-sm">
        {hosting.routes.map((route) => (
          <li
            key={route.hostname}
            className="grid gap-1 px-5 py-3 sm:grid-cols-[8rem_minmax(0,1fr)_auto] sm:items-center sm:gap-4"
          >
            <span className="text-muted-foreground">{KIND[route.kind]}</span>
            <SiteAddress url={route.url} />
            <span className="text-muted-foreground">Deployment {route.deployment_number}</span>
          </li>
        ))}
      </ul>
    </Panel>
  )
}
