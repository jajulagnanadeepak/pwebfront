"use client"

import { zodResolver } from "@hookform/resolvers/zod"
import { CircleCheck, CircleDashed } from "lucide-react"
import { useForm } from "react-hook-form"
import { toast } from "sonner"

import { CopyButton } from "@/components/copy-button"
import { Code } from "@/components/details"
import { Confirm } from "@/components/forms/confirm"
import { showFormError } from "@/components/forms/field"
import { TextField } from "@/components/projects/fields"
import { RoutesList, SubdomainSettings } from "@/components/hosting/settings"
import { ProjectFrame } from "@/components/projects/project-frame"
import { EmptyState, Panel, QueryView, Section } from "@/components/states"
import { Time } from "@/components/time"
import { Button } from "@/components/ui/button"
import { errorMessage, type Domain, type Project } from "@/lib/api"
import {
  useAddDomain,
  useDomains,
  useHosting,
  useRemoveDomain,
  useVerifyDomain,
} from "@/lib/queries"
import { domainSchema, type DomainForm } from "@/lib/schemas"

function AddDomain({ slug }: { slug: string }) {
  const add = useAddDomain(slug)
  const form = useForm<DomainForm>({
    resolver: zodResolver(domainSchema),
    defaultValues: { hostname: "" },
  })

  async function submit({ hostname }: DomainForm) {
    try {
      const domain = await add.mutateAsync(hostname)
      form.reset()
      toast.success(`${domain.hostname} added`)
    } catch (error) {
      showFormError(form, error)
    }
  }

  return (
    <Panel className="p-5 sm:p-6">
      <form onSubmit={form.handleSubmit(submit)} noValidate className="max-w-md space-y-5">
        <TextField
          form={form}
          name="hostname"
          label="Domain"
          placeholder="www.example.com"
          autoComplete="off"
        />
        <Button type="submit" disabled={add.isPending}>
          Add domain
        </Button>
      </form>
    </Panel>
  )
}

function RecordRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-center justify-between gap-3 px-4 py-1.5">
      <dt className="w-14 shrink-0 text-sm text-muted-foreground">{label}</dt>
      <dd className="flex min-w-0 flex-1 items-center justify-between gap-2">
        <Code>{value}</Code>
        <CopyButton text={value} label={`Copy ${label.toLowerCase()}`} />
      </dd>
    </div>
  )
}

function DomainItem({ slug, domain }: { slug: string; domain: Domain }) {
  const verify = useVerifyDomain(slug)
  const remove = useRemoveDomain(slug)
  const verified = domain.status === "verified"

  function check() {
    verify.mutate(domain.id, {
      onSuccess: (result) => {
        if (result.status === "verified") toast.success(`${result.hostname} verified`)
      },
      onError: (error) => toast.error(errorMessage(error)),
    })
  }

  return (
    <li>
      <Panel className="space-y-4 p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0 space-y-1">
            <h3 className="text-base break-all">{domain.hostname}</h3>
            <p className="flex items-center gap-2 text-sm">
              {verified ? (
                <CircleCheck className="size-4 text-success" aria-hidden="true" />
              ) : (
                <CircleDashed className="size-4 text-muted-foreground" aria-hidden="true" />
              )}
              {verified ? "Ownership verified" : "Waiting for your DNS record"}
            </p>
          </div>
          <div className="flex gap-2">
            {!verified && (
              <Button size="sm" onClick={check} disabled={verify.isPending}>
                {verify.isPending ? "Checking DNS" : "Check DNS"}
              </Button>
            )}
            <Confirm
              trigger={
                <Button variant="outline" size="sm">
                  Remove
                </Button>
              }
              title={`Remove ${domain.hostname}?`}
              description="To add it again later, you will have to verify it again."
              action="Remove domain"
              onConfirm={async () => {
                await remove.mutateAsync(domain.id)
                toast.success(`${domain.hostname} removed`)
              }}
            />
          </div>
        </div>
        {!verified && (
          <>
            <p className="text-sm">
              Add this TXT record where you manage the domain, then check DNS.
            </p>
            <dl className="divide-y rounded-md border">
              <RecordRow label="Name" value={domain.record_name} />
              <RecordRow label="Value" value={domain.record_value} />
            </dl>
            {domain.last_error && domain.last_checked_at && (
              <p role="status" className="text-sm text-muted-foreground">
                {domain.last_error} Checked <Time iso={domain.last_checked_at} />. DNS changes can
                take up to an hour.
              </p>
            )}
          </>
        )}
      </Panel>
    </li>
  )
}

function Domains({ project }: { project: Project }) {
  const domains = useDomains(project.slug)
  const hosting = useHosting(project.slug)
  return (
    <>
      <Section
        title="Platform address"
        description="Every project gets one, made from its name. It serves the live deployment."
      >
        <QueryView query={hosting}>
          {(data) => <SubdomainSettings project={project} hosting={data} />}
        </QueryView>
      </Section>
      <Section
        title="Routes"
        description="Every address the gateway sends to this project, and the deployment it serves. Each published deployment has its own."
      >
        <QueryView query={hosting}>{(data) => <RoutesList hosting={data} />}</QueryView>
      </Section>
      <Section
        title="Your domains"
        description="Prove ownership with a DNS record. A verified domain serves the live deployment as soon as its DNS points at this platform. Automatic public HTTPS certificates are planned."
      >
        <AddDomain slug={project.slug} />
        <QueryView query={domains}>
          {(items) =>
            items.length ? (
              <ul className="space-y-4">
                {items.map((domain) => (
                  <DomainItem key={domain.id} slug={project.slug} domain={domain} />
                ))}
              </ul>
            ) : (
              <EmptyState title="No domains yet">
                Add a domain you own to get its DNS record.
              </EmptyState>
            )
          }
        </QueryView>
      </Section>
    </>
  )
}

export function DomainsView() {
  return <ProjectFrame>{(project) => <Domains project={project} />}</ProjectFrame>
}
