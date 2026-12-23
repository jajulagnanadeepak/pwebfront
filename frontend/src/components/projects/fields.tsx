"use client"

import {
  Controller,
  type FieldValues,
  type Path,
  type UseFormReturn,
  useWatch,
} from "react-hook-form"

import { Field } from "@/components/forms/field"
import { SimpleSelect } from "@/components/forms/simple-select"
import { Input } from "@/components/ui/input"
import type { BuildSettings, FrameworkPreset, Project } from "@/lib/api"
import type { ProjectForm, RepositoryForm } from "@/lib/schemas"

type FormLike<T extends FieldValues> = UseFormReturn<T>

const NODE_VERSIONS = [
  { value: "auto", label: "From the repository" },
  { value: "26", label: "Node.js 26" },
  { value: "24", label: "Node.js 24" },
  { value: "22", label: "Node.js 22" },
]

/** Error text for a field path such as repository.url. */
function errorAt(form: { formState: { errors: object } }, path: string): string | undefined {
  let node: unknown = form.formState.errors
  for (const part of path.split(".")) node = (node as Record<string, unknown> | undefined)?.[part]
  return (node as { message?: string } | undefined)?.message
}

export function TextField<T extends FieldValues>({
  form,
  name,
  label,
  hint,
  ...input
}: {
  form: FormLike<T>
  name: Path<T>
  label: string
  hint?: string
  placeholder?: string
  type?: string
  autoComplete?: string
  className?: string
}) {
  return (
    <Field label={label} hint={hint} error={errorAt(form, name)}>
      {(control) => <Input {...input} {...control} {...form.register(name)} />}
    </Field>
  )
}

export function RepositoryFields<T extends FieldValues>({
  form,
  prefix = "",
}: {
  form: FormLike<T>
  prefix?: string
}) {
  const name = (field: keyof RepositoryForm) => `${prefix}${field}` as Path<T>
  return (
    <div className="space-y-5">
      <TextField
        form={form}
        name={name("url")}
        label="Repository URL"
        placeholder="https://github.com/you/app"
        autoComplete="off"
        hint="An HTTPS address. Never put a token in it: private GitHub repositories use the GitHub App."
      />
      <div className="grid gap-5 sm:grid-cols-2">
        <TextField
          form={form}
          name={name("default_branch")}
          label="Default branch"
          autoComplete="off"
        />
        <TextField
          form={form}
          name={name("root_directory")}
          label="App folder"
          autoComplete="off"
          hint="Use . unless the app is in a subfolder."
        />
      </div>
    </div>
  )
}

export function BuildFields<T extends FieldValues & ProjectForm>({
  form,
  frameworks,
}: {
  form: FormLike<T>
  frameworks: FrameworkPreset[]
}) {
  const name = (field: keyof ProjectForm) => field as unknown as Path<T>
  const detecting = useWatch({ control: form.control, name: name("framework") }) === "auto"
  const detected = detecting ? "Detected from the repository" : "None"

  function applyPreset(id: string) {
    const preset = frameworks.find((item) => item.id === id)
    if (!preset) return
    const values: Record<string, string> = {
      install_command: preset.install_command ?? "",
      build_command: preset.build_command ?? "",
      output_directory: preset.output_directory ?? "",
    }
    if (id === "auto") values.node_version = "auto"
    else if (form.getValues(name("node_version")) === "auto") values.node_version = "24"
    for (const [field, value] of Object.entries(values)) {
      form.setValue(name(field as keyof ProjectForm), value as never, {
        shouldDirty: true,
        shouldValidate: form.formState.isSubmitted,
      })
    }
  }

  return (
    <div className="space-y-5">
      <div className="grid gap-5 sm:grid-cols-2">
        <Field
          label="Framework"
          hint={
            detecting
              ? "Each build reads the repository. Fill in a field below only to override it."
              : "Changing this resets the commands below to its defaults."
          }
          error={errorAt(form, "framework")}
        >
          {(control) => (
            <Controller
              control={form.control}
              name={name("framework")}
              render={({ field }) => (
                <SimpleSelect
                  {...control}
                  value={field.value}
                  onChange={(value) => {
                    field.onChange(value)
                    applyPreset(value)
                  }}
                  options={frameworks.map((item) => ({ value: item.id, label: item.name }))}
                />
              )}
            />
          )}
        </Field>
        <Field label="Node.js version" error={errorAt(form, "node_version")}>
          {(control) => (
            <Controller
              control={form.control}
              name={name("node_version")}
              render={({ field }) => (
                <SimpleSelect
                  {...control}
                  value={field.value}
                  onChange={field.onChange}
                  options={NODE_VERSIONS}
                />
              )}
            />
          )}
        </Field>
      </div>
      <div className="grid gap-5 sm:grid-cols-2">
        <TextField
          form={form}
          name={name("install_command")}
          label="Install command"
          placeholder={detected}
          className="font-mono text-xs"
          autoComplete="off"
        />
        <TextField
          form={form}
          name={name("build_command")}
          label="Build command"
          placeholder={detected}
          className="font-mono text-xs"
          autoComplete="off"
        />
      </div>
      <TextField
        form={form}
        name={name("output_directory")}
        label="Output folder"
        className="font-mono text-xs sm:max-w-xs"
        autoComplete="off"
        placeholder={detecting ? "Detected from the repository" : undefined}
        hint="Where the build leaves its files, relative to the app folder. It must contain index.html."
      />
    </div>
  )
}

export function toBuildSettings(values: ProjectForm): BuildSettings & { name: string } {
  return {
    name: values.name,
    framework: values.framework,
    install_command: values.install_command || null,
    build_command: values.build_command || null,
    output_directory: values.output_directory || null,
    node_version: values.node_version === "auto" ? null : values.node_version,
  }
}

export function fromProject(project: Project): ProjectForm {
  return {
    name: project.name,
    framework: project.framework,
    install_command: project.install_command ?? "",
    build_command: project.build_command ?? "",
    output_directory: project.output_directory ?? "",
    node_version: (project.node_version ?? "auto") as ProjectForm["node_version"],
  }
}
