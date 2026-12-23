"use client"

import { zodResolver } from "@hookform/resolvers/zod"
import { Trash2 } from "lucide-react"
import { useState } from "react"
import { Controller, useForm } from "react-hook-form"
import { toast } from "sonner"

import { Confirm } from "@/components/forms/confirm"
import { Field, showFormError } from "@/components/forms/field"
import { SecretInput } from "@/components/forms/secret-input"
import { ENVIRONMENTS, SimpleSelect } from "@/components/forms/simple-select"
import { TextField } from "@/components/projects/fields"
import { ProjectFrame } from "@/components/projects/project-frame"
import { EmptyState, Panel, QueryView, Section } from "@/components/states"
import { Time } from "@/components/time"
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
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { errorMessage, type Variable } from "@/lib/api"
import {
  useCreateVariable,
  useDeleteVariable,
  useUpdateVariable,
  useVariables,
} from "@/lib/queries"
import { variableSchema, type VariableForm } from "@/lib/schemas"

export function AddVariable({ slug }: { slug: string }) {
  const create = useCreateVariable(slug)
  const form = useForm<VariableForm>({
    resolver: zodResolver(variableSchema),
    defaultValues: { key: "", value: "", environment: "production" },
  })
  const { errors } = form.formState

  async function submit(values: VariableForm) {
    try {
      await create.mutateAsync(values)
      form.reset({ key: "", value: "", environment: values.environment })
      toast.success(`${values.key} added`)
    } catch (error) {
      showFormError(form, error)
    }
  }

  return (
    <Panel className="p-5 sm:p-6">
      <form onSubmit={form.handleSubmit(submit)} noValidate className="space-y-5">
        <div className="grid items-start gap-5 md:grid-cols-[1fr_1fr_10rem]">
          <TextField
            form={form}
            name="key"
            label="Name"
            placeholder="VITE_API_URL"
            className="font-mono text-xs"
            autoComplete="off"
          />
          <Field label="Value" error={errors.value?.message}>
            {(control) => (
              <SecretInput {...control} {...form.register("value")} autoComplete="new-password" />
            )}
          </Field>
          <Field label="Environment" error={errors.environment?.message}>
            {(control) => (
              <Controller
                control={form.control}
                name="environment"
                render={({ field }) => (
                  <SimpleSelect
                    {...control}
                    value={field.value}
                    onChange={field.onChange}
                    options={ENVIRONMENTS}
                  />
                )}
              />
            )}
          </Field>
        </div>
        <Button type="submit" disabled={create.isPending}>
          Add variable
        </Button>
      </form>
    </Panel>
  )
}

function ReplaceValue({ slug, variable }: { slug: string; variable: Variable }) {
  const [open, setOpen] = useState(false)
  const [value, setValue] = useState("")
  const update = useUpdateVariable(slug)

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        setOpen(next)
        setValue("")
        update.reset()
      }}
    >
      <DialogTrigger asChild>
        <Button variant="outline" size="sm">
          Replace value
        </Button>
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Replace {variable.key}</DialogTitle>
          <DialogDescription>
            The old value is overwritten and cannot be recovered.
          </DialogDescription>
        </DialogHeader>
        <form
          className="space-y-5"
          onSubmit={(event) => {
            event.preventDefault()
            update.mutate(
              { id: variable.id, value },
              {
                onSuccess: () => {
                  setOpen(false)
                  setValue("")
                  toast.success(`${variable.key} replaced`)
                },
              },
            )
          }}
        >
          <Field label="New value" error={update.error ? errorMessage(update.error) : undefined}>
            {(control) => (
              <SecretInput
                {...control}
                value={value}
                autoComplete="new-password"
                onChange={(event) => setValue(event.target.value)}
              />
            )}
          </Field>
          <DialogFooter>
            <Button type="submit" disabled={update.isPending}>
              Replace value
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

function VariableTable({ slug, variables }: { slug: string; variables: Variable[] }) {
  const remove = useDeleteVariable(slug)
  return (
    <Panel className="overflow-hidden">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead className="pl-4">Name</TableHead>
            <TableHead>Environment</TableHead>
            <TableHead>Updated</TableHead>
            <TableHead className="pr-4 text-right">Actions</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {variables.map((variable) => (
            <TableRow key={variable.id}>
              <TableCell className="pl-4 font-mono text-xs">{variable.key}</TableCell>
              <TableCell>
                {variable.environment === "production" ? "Production" : "Preview"}
              </TableCell>
              <TableCell className="text-muted-foreground">
                <Time iso={variable.updated_at} />
              </TableCell>
              <TableCell className="pr-4">
                <div className="flex justify-end gap-1">
                  <ReplaceValue slug={slug} variable={variable} />
                  <Confirm
                    trigger={
                      <Button variant="ghost" size="icon-sm" aria-label={`Delete ${variable.key}`}>
                        <Trash2 />
                      </Button>
                    }
                    title={`Delete ${variable.key}?`}
                    description="Later builds will not receive it. The value cannot be recovered."
                    action="Delete variable"
                    onConfirm={async () => {
                      await remove.mutateAsync(variable.id)
                      toast.success(`${variable.key} deleted`)
                    }}
                  />
                </div>
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Panel>
  )
}

function Variables({ slug }: { slug: string }) {
  const variables = useVariables(slug)
  return (
    <>
      <Section
        title="Add a variable"
        description="Values are encrypted before they are stored, and nobody can read them back here. A frontend build copies the variables it uses into public files, so do not add server passwords."
      >
        <AddVariable slug={slug} />
      </Section>
      <Section title="Saved variables">
        <QueryView query={variables}>
          {(items) =>
            items.length ? (
              <VariableTable slug={slug} variables={items} />
            ) : (
              <EmptyState title="No variables yet">
                Add the settings your build reads, such as an API address.
              </EmptyState>
            )
          }
        </QueryView>
      </Section>
    </>
  )
}

export function VariablesView() {
  return <ProjectFrame>{(project) => <Variables slug={project.slug} />}</ProjectFrame>
}
