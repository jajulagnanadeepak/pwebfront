"use client"

import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import type { DailyBuilds } from "@/lib/api"
import { shortDay } from "@/lib/format"
import { cn } from "@/lib/utils"

/** Builds per day on one shared scale. Successes rise from the line and failures hang below. */
export function DailyChart({
  daily,
  format = shortDay,
  unit = "Day",
}: {
  daily: DailyBuilds[]
  /** How to write a bar's key: a calendar day by default, or an hour. */
  format?: (key: string) => string
  unit?: string
}) {
  const up = Math.max(1, ...daily.map((day) => day.succeeded))
  const down = Math.max(0, ...daily.map((day) => day.failed))
  const total = up + down
  const gap = daily.length > 31 ? "gap-px" : "gap-[2px]"

  return (
    <figure className="space-y-4">
      <figcaption className="flex flex-wrap gap-x-5 gap-y-1 text-sm">
        <span className="flex items-center gap-2">
          <span className="size-3 rounded-[2px] bg-success" aria-hidden="true" />
          Succeeded
        </span>
        <span className="flex items-center gap-2">
          <span className="size-3 rounded-[2px] bg-failure" aria-hidden="true" />
          Failed, below the line
        </span>
      </figcaption>
      <div className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3" aria-hidden="true">
        <div className="relative w-5 text-right text-xs text-muted-foreground tabular-nums">
          <span className="absolute top-0 right-0 -translate-y-1/2">{up}</span>
          <span
            className="absolute right-0 -translate-y-1/2"
            style={{ top: `${(up / total) * 100}%` }}
          >
            0
          </span>
          {down > 0 && <span className="absolute right-0 bottom-0 translate-y-1/2">{down}</span>}
        </div>
        <div className={cn("relative flex h-52", gap)}>
          <span className="absolute inset-x-0 top-0 border-t border-dashed" />
          <span
            className="absolute inset-x-0 h-px bg-input"
            style={{ top: `${(up / total) * 100}%` }}
          />
          {daily.map((day) => (
            <Tooltip key={day.day}>
              <TooltipTrigger asChild>
                <span className="relative flex-1 hover:bg-accent">
                  <span
                    className="absolute inset-x-0 mx-auto max-w-6 rounded-t-[4px] bg-success"
                    style={{
                      height: `${(day.succeeded / total) * 100}%`,
                      bottom: `${(down / total) * 100}%`,
                    }}
                  />
                  <span
                    className="absolute inset-x-0 mx-auto max-w-6 rounded-b-[4px] bg-failure"
                    style={{
                      height: `${(day.failed / total) * 100}%`,
                      top: `calc(${(up / total) * 100}% + 1px)`,
                    }}
                  />
                </span>
              </TooltipTrigger>
              <TooltipContent>
                <p className="font-medium">{format(day.day)}</p>
                <p>
                  {day.succeeded} succeeded, {day.failed} failed
                </p>
              </TooltipContent>
            </Tooltip>
          ))}
        </div>
        <span />
        <div className="flex justify-between pt-3 text-xs text-muted-foreground">
          <span>{format(daily[0]!.day)}</span>
          <span>{format(daily.at(-1)!.day)}</span>
        </div>
      </div>
      <details className="text-sm">
        <summary className="w-fit cursor-pointer link">Show as a table</summary>
        <table className="mt-3 w-full max-w-sm tabular-nums">
          <thead className="text-left text-muted-foreground">
            <tr>
              <th className="py-1 font-medium">{unit}</th>
              <th className="py-1 text-right font-medium">Succeeded</th>
              <th className="py-1 text-right font-medium">Failed</th>
            </tr>
          </thead>
          <tbody>
            {daily
              .filter((day) => day.succeeded || day.failed)
              .map((day) => (
                <tr key={day.day} className="border-t">
                  <td className="py-1">{format(day.day)}</td>
                  <td className="py-1 text-right">{day.succeeded}</td>
                  <td className="py-1 text-right">{day.failed}</td>
                </tr>
              ))}
          </tbody>
        </table>
      </details>
    </figure>
  )
}
