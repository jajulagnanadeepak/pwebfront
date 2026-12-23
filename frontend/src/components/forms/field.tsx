"use client"

import { useId, type ReactNode } from "react"
import type { FieldValues, Path, UseFormReturn } from "react-hook-form"
import { toast } from "sonner"

import { Label } from "@/components/ui/label"
import { ApiError, errorMessage } from "@/lib/api"

export interface ControlProps {
  id: string
  "aria-invalid": boolean
  "aria-describedby": string | undefined
}

/** A label, a control, its hint and its error, wired together for assistive technology. */
export function Field({
  label,
  hint,
  error,
  children,
}: {
  label: string
  hint?: ReactNode
  error?: string
  children: (props: ControlProps) => ReactNode
}) {
  const id = useId()
  const described = [hint && `${id}-hint`, error && `${id}-error`].filter(Boolean).join(" ")
  return (
    <div className="space-y-2">
      <Label htmlFor={id}>{label}</Label>
      {children({ id, "aria-invalid": Boolean(error), "aria-describedby": described || undefined })}
      {hint && (
        <p id={`${id}-hint`} className="text-xs text-muted-foreground">
          {hint}
        </p>
      )}
      {error && (
        <p id={`${id}-error`} role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
    </div>
  )
}

/** Put the API's field errors next to their inputs, and anything else in a toast. */
export function showFormError<T extends FieldValues>(
  form: UseFormReturn<T>,
  error: unknown,
  prefix = "",
) {
  let placed = false
  if (error instanceof ApiError) {
    for (const [name, message] of Object.entries(error.fields)) {
      const path = `${prefix}${name}` as Path<T>
      if (form.getFieldState(path) && path.split(".")[0]! in form.getValues()) {
        form.setError(path, { message }, { shouldFocus: !placed })
        placed = true
      }
    }
  }
  if (!placed) toast.error(errorMessage(error))
}
