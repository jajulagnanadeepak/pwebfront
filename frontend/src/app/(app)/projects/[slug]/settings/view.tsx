"use client"

import { zodResolver } from "@hookform/resolvers/zod"
import { useQueryClient } from "@tanstack/react-query"
import { useRouter } from "next/navigation"
import { useForm, useWatch } from "react-hook-form"
import { toast } from "sonner"

import { Confirm } from "@/components/forms/confirm"
import { showFormError } from "@/components/forms/field"
import { AutoDeploySettings, PublishingSettings } from "@/components/hosting/settings"
import {
  BuildFields,
  fromProject,
  RepositoryFields,
  TextField,
  toBuildSettings,
} from "@/components/projects/fields"
import { RepositoryCheck } from "@/components/projects/github-source"
import { ProjectFrame } from "@/components/projects/project-frame"
import { Panel, QueryView, Section } from "@/components/states"
import { Button } from "@/components/ui/button"
import { api, type FrameworkPreset, type Project } from "@/lib/api"
import {
  keys,
  usePlatformInfo,
  useRemoveRepository,
  useSetRepository,
  useUpdateProject,
} from "@/lib/queries"
import {
  projectSchema,
  repositorySchema,
  type ProjectForm,
  type RepositoryForm,
} from "@/lib/schemas"

function GeneralSettings({
  project,
  frameworks,
}: {
  project: Project
  frameworks: FrameworkPreset[]
}) {
  const update = useUpdateProject(project.slug)
  const form = useForm<ProjectForm>({
    resolver: zodResolver(projectSchema),
    defaultValues: fromProject(project),
  })

  async function submit(values: ProjectForm) {
    try {
      const saved = await update.mutateAsync(toBuildSettings(values))
      form.reset(fromProject(saved))
      toast.success("Changes saved")
    } catch (error) {
      showFormError(form, error)
    }
  }

  return (
    <Panel className="p-5 sm:p-6">
      <form onSubmit={form.handleSubmit(submit)} noValidate className="space-y-5">
        <TextField
          form={form}
          name="name"
          label="Project name"
          autoComplete="off"
          hint={`The address stays ${project.default_hostname}; change it under Domains.`}
        />
        <BuildFields form={form} frameworks={frameworks} />
        <Button type="submit" disabled={update.isPending || !form.formState.isDirty}>
          Save changes
        </Button>
      </form>
    </Panel>
  )
}

function RepositorySettings({ project }: { project: Project }) {
  const { repository } = project
  const save = useSetRepository(project.slug)
  const remove = useRemoveRepository(project.slug)
  const empty: RepositoryForm = { url: "", default_branch: "main", root_directory: "." }
  const form = useForm<RepositoryForm>({
    resolver: zodResolver(repositorySchema),
    defaultValues: repository
      ? {
          url: repository.url,
          default_branch: repository.default_branch,
          root_directory: repository.root_directory,
        }
      : empty,
  })

  const watched = useWatch({ control: form.control })

  async function submit(values: RepositoryForm) {
    try {
      const saved = await save.mutateAsync(values)
      form.reset({ ...values, url: saved.repository?.url ?? values.url })
      toast.success("Repository saved")
    } catch (error) {
      showFormError(form, error)
    }
  }

  return (
    <Panel className="p-5 sm:p-6">
      <form onSubmit={form.handleSubmit(submit)} noValidate className="space-y-5">
        <RepositoryFields form={form} />
        {repository?.full_name && !form.formState.isDirty && (
          <p className="text-sm text-muted-foreground">
            GitHub confirmed <strong className="font-medium">{repository.full_name}</strong>
            {repository.is_private
              ? ", a private repository. Builds read it with a read-only token from the GitHub App."
              : ", a public repository."}
          </p>
        )}
        <RepositoryCheck
          url={watched.url ?? ""}
          branch={watched.default_branch ?? ""}
          rootDirectory={watched.root_directory ?? "."}
          onBranch={(branch) => form.setValue("default_branch", branch, { shouldDirty: true })}
        />
        <div className="flex flex-wrap gap-2">
          <Button type="submit" disabled={save.isPending || !form.formState.isDirty}>
            Save repository
          </Button>
          {repository && (
            <Confirm
              trigger={
                <Button type="button" variant="outline">
                  Disconnect
                </Button>
              }
              title="Disconnect this repository?"
              description="You cannot queue deployments until you connect one again. The history stays."
              action="Disconnect"
              onConfirm={async () => {
                await remove.mutateAsync(undefined)
                form.reset(empty)
                toast.success("Repository disconnected")
              }}
            />
          )}
        </div>
      </form>
    </Panel>
  )
}

function DeleteProject({ project }: { project: Project }) {
  const router = useRouter()
  const client = useQueryClient()

  async function remove() {
    await api(`/projects/${project.slug}`, { method: "DELETE" })
    toast.success(`${project.name} deleted`)
    router.replace("/projects")
    // This project is gone, so drop its pages instead of refetching them.
    client.removeQueries({ queryKey: keys.project(project.slug) })
    for (const queryKey of [keys.dashboard, keys.deployments, keys.analytics]) {
      void client.invalidateQueries({ queryKey })
    }
    void client.invalidateQueries({ queryKey: keys.projects, exact: true })
  }

  return (
    <Confirm
      trigger={<Button variant="destructive">Delete project</Button>}
      title={`Delete ${project.name}?`}
      description="Its website stops serving within seconds, and its deployments, files, logs, variables and domains are removed. It cannot be undone."
      action="Delete project"
      typeToConfirm={project.slug}
      onConfirm={remove}
    />
  )
}

export function SettingsView() {
  const info = usePlatformInfo()
  return (
    <ProjectFrame>
      {(project) => (
        <div className="max-w-3xl space-y-10">
          <Section title="Name and build">
            <QueryView query={info}>
              {(data) => <GeneralSettings project={project} frameworks={data.frameworks} />}
            </QueryView>
          </Section>
          <Section title="Repository">
            <RepositorySettings project={project} />
          </Section>
          <Section title="Publishing" description="How successful builds reach visitors.">
            <PublishingSettings project={project} />
          </Section>
          <Section
            title="Deploy on push"
            description="Build and publish the default branch whenever it receives a commit."
          >
            <AutoDeploySettings project={project} />
          </Section>
          <Section
            title="Delete project"
            description="Removes the project and everything that belongs to it."
          >
            <DeleteProject project={project} />
          </Section>
        </div>
      )}
    </ProjectFrame>
  )
}
