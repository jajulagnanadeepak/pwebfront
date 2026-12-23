import { cn } from "@/lib/utils"

/** The mark is a small build trace: four builds, one of which failed. */
export function Logo({ className }: { className?: string }) {
  return (
    <span className={cn("inline-flex items-center gap-2.5", className)}>
      <svg viewBox="0 0 24 24" className="size-6" aria-hidden="true">
        <g className="fill-primary">
          <rect x="2" y="8" width="4" height="7" rx="1" />
          <rect x="7.5" y="3" width="4" height="12" rx="1" />
          <rect x="18.5" y="5" width="4" height="10" rx="1" />
        </g>
        <rect x="13" y="16.5" width="4" height="5" rx="1" className="fill-foreground" />
      </svg>
      <span className="font-semibold [font-stretch:116%]">PWeb Deployment</span>
    </span>
  )
}
