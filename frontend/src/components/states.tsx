import { TriangleAlert } from "lucide-react"
import Link from "next/link"
import type { ReactNode } from "react"

import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import { ApiError, errorMessage } from "@/lib/api"
import { cn } from "@/lib/utils"

export function PageHeader({
  title,
  description,
  actions,
}: {
  title: ReactNode
  description?: ReactNode
  actions?: ReactNode
}) {
  return (
    <header className="flex flex-wrap items-start justify-between gap-x-6 gap-y-4">
      <div className="min-w-0 space-y-1.5">
        <h1 className="text-2xl leading-tight break-words">{title}</h1>
        {description && (
          <div className="max-w-prose text-sm text-muted-foreground">{description}</div>
        )}
      </div>
      {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
    </header>
  )
}

export function Section({
  title,
  description,
  actions,
  children,
  className,
}: {
  title: string
  description?: ReactNode
  actions?: ReactNode
  children: ReactNode
  className?: string
}) {
  return (
    <section className={cn("space-y-4", className)}>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="space-y-1">
          <h2 className="text-base">{title}</h2>
          {description && (
            <p className="max-w-prose text-sm text-muted-foreground">{description}</p>
          )}
        </div>
        {actions}
      </div>
      {children}
    </section>
  )
}

export function Panel({ className, children }: { className?: string; children: ReactNode }) {
  return <div className={cn("rounded-lg border bg-surface", className)}>{children}</div>
}

export function EmptyState({
  title,
  children,
  action,
}: {
  title: string
  children: ReactNode
  action?: ReactNode
}) {
  return (
    <div className="flex flex-col items-start gap-4 rounded-lg border border-dashed p-6 sm:p-8">
      <div className="space-y-1.5">
        <h2 className="text-base">{title}</h2>
        <div className="max-w-prose text-sm text-muted-foreground">{children}</div>
      </div>
      {action}
    </div>
  )
}

export function ErrorState({
  error,
  onRetry,
  backTo,
}: {
  error: unknown
  onRetry?: () => void
  backTo?: { href: string; label: string }
}) {
  const missing = error instanceof ApiError && error.status === 404
  return (
    <div role="alert" className="flex flex-col items-start gap-4 rounded-lg border bg-surface p-6">
      <div className="flex gap-3">
        <TriangleAlert className="mt-0.5 size-5 shrink-0 text-destructive" aria-hidden="true" />
        <div className="space-y-1">
          <p className="font-medium">{missing ? errorMessage(error) : "This did not load"}</p>
          <p className="text-sm text-muted-foreground">
            {missing
              ? "It may have been deleted, or the address may be wrong."
              : errorMessage(error)}
          </p>
        </div>
      </div>
      <div className="flex gap-2">
        {onRetry && !missing && (
          <Button variant="outline" size="sm" onClick={onRetry}>
            Try again
          </Button>
        )}
        {backTo && (
          <Button variant="outline" size="sm" asChild>
            <Link href={backTo.href}>{backTo.label}</Link>
          </Button>
        )}
      </div>
    </div>
  )
}

export function LoadingRows({ rows = 4, label = "Loading" }: { rows?: number; label?: string }) {
  return (
    <div role="status" aria-label={label} className="space-y-3">
      {Array.from({ length: rows }, (_, index) => (
        <Skeleton key={index} className="h-12 w-full" />
      ))}
    </div>
  )
}

/** Shows the loading, error or ready state of a query. */
export function QueryView<T>({
  query,
  loading,
  backTo,
  children,
}: {
  query: { data: T | undefined; error: unknown; refetch: () => unknown }
  loading?: ReactNode
  backTo?: { href: string; label: string }
  children: (data: T) => ReactNode
}) {
  if (query.data !== undefined) return children(query.data)
  if (query.error) {
    return <ErrorState error={query.error} onRetry={() => void query.refetch()} backTo={backTo} />
  }
  return loading ?? <LoadingRows />
}

/** Placeholders shaped like project cards, so the page does not jump when they arrive. */
export function CardsLoading({ count = 3, label = "Loading projects" }) {
  return (
    <ul role="status" aria-label={label} className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
      {Array.from({ length: count }, (_, index) => (
        <li key={index} className="space-y-5 rounded-lg border bg-surface p-5">
          <div className="space-y-2">
            <Skeleton className="h-5 w-2/5" />
            <Skeleton className="h-4 w-3/5" />
          </div>
          <Skeleton className="h-10 w-full" />
          <div className="flex justify-between">
            <Skeleton className="h-4 w-16" />
            <Skeleton className="h-4 w-20" />
          </div>
        </li>
      ))}
    </ul>
  )
}

/** Placeholders for the overview: four numbers, project cards and a table. */
export function OverviewLoading() {
  return (
    <div role="status" aria-label="Loading overview" className="space-y-10">
      <div className="grid grid-cols-2 gap-px overflow-hidden rounded-lg border bg-border lg:grid-cols-4">
        {Array.from({ length: 4 }, (_, index) => (
          <div key={index} className="space-y-2 bg-surface p-5">
            <Skeleton className="h-8 w-12" />
            <Skeleton className="h-4 w-28" />
          </div>
        ))}
      </div>
      <CardsLoading count={3} label="Loading projects" />
      <LoadingRows rows={4} label="Loading deployments" />
    </div>
  )
}

/** Placeholders for a page of facts, such as a deployment. */
export function DetailLoading({ label = "Loading" }: { label?: string }) {
  return (
    <div role="status" aria-label={label} className="space-y-8">
      <div className="space-y-2">
        <Skeleton className="h-8 w-64" />
        <Skeleton className="h-4 w-40" />
      </div>
      <Skeleton className="h-9 w-full max-w-xl" />
      <div className="space-y-px overflow-hidden rounded-lg border">
        {Array.from({ length: 6 }, (_, index) => (
          <div key={index} className="flex gap-6 bg-surface px-5 py-3.5">
            <Skeleton className="h-4 w-28" />
            <Skeleton className="h-4 w-1/2" />
          </div>
        ))}
      </div>
    </div>
  )
}
