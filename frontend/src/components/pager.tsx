import { Button } from "@/components/ui/button"

/** "26 to 50 of 340", with buttons for the page before and after. */
export function Pager({
  offset,
  shown,
  total,
  pageSize,
  onChange,
  previous = "Newer",
  next = "Older",
}: {
  offset: number
  shown: number
  total: number
  pageSize: number
  onChange: (offset: number) => void
  previous?: string
  next?: string
}) {
  return (
    <nav aria-label="Pages" className="flex flex-wrap items-center justify-between gap-4">
      <p className="text-sm text-muted-foreground" aria-live="polite">
        {shown === 0 ? "Nothing to show" : `${offset + 1} to ${offset + shown} of ${total}`}
      </p>
      {total > pageSize && (
        <div className="flex gap-2">
          <Button
            variant="outline"
            size="sm"
            disabled={offset === 0}
            onClick={() => onChange(Math.max(0, offset - pageSize))}
          >
            {previous}
          </Button>
          <Button
            variant="outline"
            size="sm"
            disabled={offset + pageSize >= total}
            onClick={() => onChange(offset + pageSize)}
          >
            {next}
          </Button>
        </div>
      )}
    </nav>
  )
}
