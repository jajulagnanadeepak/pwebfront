import { Panel } from "@/components/states"
import { Time } from "@/components/time"
import type { Activity } from "@/lib/api"

const LABELS: Record<string, string> = {
  "hosting.activated": "Went live",
  "hosting.rolled_back": "Rolled back",
  "hosting.offline": "Taken offline",
  "hosting.published": "Published",
  "hosting.unpublished": "Unpublished",
  "hosting.artifact_deleted": "Files deleted",
  "hosting.settings": "Settings changed",
  "hosting.cleanup": "Cleaned up",
  "hosting.webhook_secret": "Webhook secret",
  "hosting.webhook_removed": "Webhook removed",
}

/** Production changes, newest first. */
export function HostingHistory({ events }: { events: Activity[] }) {
  if (!events.length) {
    return <p className="text-sm text-muted-foreground">No production changes yet.</p>
  }
  return (
    <Panel>
      <ol className="divide-y text-sm">
        {events.map((event) => (
          <li
            key={event.id}
            className="grid gap-1 px-5 py-3 sm:grid-cols-[9rem_minmax(0,1fr)_auto] sm:gap-4"
          >
            <span className="font-medium">{LABELS[event.action] ?? event.action}</span>
            <span className="min-w-0 break-words">{event.summary}</span>
            <span className="text-muted-foreground">
              <Time iso={event.created_at} />
            </span>
          </li>
        ))}
      </ol>
    </Panel>
  )
}
