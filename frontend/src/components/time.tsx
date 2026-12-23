import { fullDate, timeAgo } from "@/lib/format"

export function Time({ iso, className }: { iso: string; className?: string }) {
  return (
    <time dateTime={iso} title={fullDate(iso)} className={className}>
      {timeAgo(iso)}
    </time>
  )
}
