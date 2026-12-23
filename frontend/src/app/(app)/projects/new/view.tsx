"use client"

import { zodResolver } from "@hookform/resolvers/zod"
import Link from "next/link"
import { useRouter } from "next/navigation"
import { useForm, useWatch } from "react-hook-form"
import { toast } from "sonner"

import { showFormError } from "@/components/forms/field"
import {
  BuildFields,
  RepositoryFields,
  TextField,
  toBuildSettings,
} from "@/components/projects/fields"
import { GitHubImport, GitHubReturn, RepositoryCheck } from "@/components/projects/github-source"
import { PageHeader, Panel, QueryView, Section } from "@/components/states"
import { Button } from "@/components/ui/button"
import type { PlatformInfo } from "@/lib/api"
import { useCreateProject, usePlatformInfo } from "@/lib/queries"
import { newProjectSchema, type NewProjectForm } from "@/lib/schemas"

function NewProjectForm({ info }: { info: PlatformInfo }) {
  const router = useRouter()
  const create = useCreateProject()
  const preset = info.frameworks[0]!
  const form = useForm<NewProjectForm>({
    resolver: zodResolver(newProjectSchema),
    defaultValues: {
      name: "",
      framework: preset.id,
      install_command: preset.install_command ?? "",
      build_command: preset.build_command ?? "",
      output_directory: preset.output_directory ?? "",
      node_version: preset.id === "auto" ? "auto" : "24",
      repository: { url: "", default_branch: "main", root_directory: "." },
    },
  })
  const repository = useWatch({ control: form.control, name: "repository" })

  async function submit(values: NewProjectForm) {
    try {
      const project = await create.mutateAsync({
        ...toBuildSettings(values),
        repository: values.repository,
      })
      toast.success(`${project.name} created`)
      router.push(`/projects/${project.slug}`)
    } catch (error) {
      showFormError(form, error)
    }
  }

  return (
    <form onSubmit={form.handleSubmit(submit)} noValidate className="max-w-3xl space-y-8">
      <Section title="Source">
        <Panel className="space-y-5 p-5 sm:p-6">
          <TextField
            form={form}
            name="name"
            label="Project name"
            autoComplete="off"
            hint={`Sets the address, for example my-shop.${info.sites_domain}.`}
          />
          <GitHubImport
            onPick={(repo) => {
              const options = { shouldDirty: true, shouldValidate: form.formState.isSubmitted }
              form.setValue("repository.url", repo.url, options)
              form.setValue("repository.default_branch", repo.default_branch, options)
              if (!form.getValues("name")) form.setValue("name", repo.name, options)
            }}
          />
          <RepositoryFields form={form} prefix="repository." />
          <RepositoryCheck
            url={repository.url}
            branch={repository.default_branch}
            rootDirectory={repository.root_directory}
            onBranch={(branch) =>
              form.setValue("repository.default_branch", branch, { shouldDirty: true })
            }
          />
        </Panel>
      </Section>
      <Section title="Build settings" description="You can change these later.">
        <Panel className="p-5 sm:p-6">
          <BuildFields form={form} frameworks={info.frameworks} />
        </Panel>
      </Section>
      <div className="flex gap-2">
        <Button type="submit" disabled={create.isPending}>
          Create project
        </Button>
        <Button variant="ghost" asChild>
          <Link href="/projects">Cancel</Link>
        </Button>
      </div>
    </form>
  )
}

export function NewProjectView() {
  const info = usePlatformInfo()
  return (
    <>
      <GitHubReturn />
      <PageHeader
        title="New project"
        description="Creating a project saves its settings. It does not start a build."
      />
      <QueryView query={info}>{(data) => <NewProjectForm info={data} />}</QueryView>
    </>
  )
}
