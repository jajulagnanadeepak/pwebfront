const UNITS: [Intl.RelativeTimeFormatUnit, number][] = [
  ["year", 31_536_000],
  ["month", 2_592_000],
  ["week", 604_800],
  ["day", 86_400],
  ["hour", 3600],
  ["minute", 60],
]
const relative = new Intl.RelativeTimeFormat("en", { numeric: "auto" })

export function timeAgo(iso: string, now = Date.now()): string {
  const seconds = Math.round((new Date(iso).getTime() - now) / 1000)
  for (const [unit, size] of UNITS) {
    if (Math.abs(seconds) >= size) return relative.format(Math.trunc(seconds / size), unit)
  }
  return "just now"
}

export function fullDate(iso: string): string {
  return new Date(iso).toLocaleString("en", { dateStyle: "medium", timeStyle: "short" })
}

/** Formats a calendar day such as 2026-12-23 without shifting it to another time zone. */
export function shortDay(day: string): string {
  return new Date(`${day}T00:00:00Z`).toLocaleDateString("en", {
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  })
}

export function duration(seconds: number | null): string {
  if (seconds === null) return "Not built"
  const whole = Math.round(seconds)
  return whole < 60 ? `${whole}s` : `${Math.floor(whole / 60)}m ${whole % 60}s`
}

export function fileSize(bytes: number): string {
  if (bytes < 1000) return `${bytes} B`
  const power = Math.min(Math.floor(Math.log10(bytes) / 3), 3)
  return `${(bytes / 1000 ** power).toFixed(1)} ${["B", "kB", "MB", "GB"][power]}`
}

export const plural = (count: number, one: string, many = `${one}s`) =>
  `${count} ${count === 1 ? one : many}`

export const shortSha = (sha: string) => sha.slice(0, 7)

export const repositoryName = (url: string) => new URL(url).pathname.slice(1)

/** "Edge on Windows" from a User-Agent header; good enough to recognise your own browsers. */
export function describeAgent(agent: string | null): string {
  if (!agent) return "Unknown browser"
  const browser = /Edg\//.test(agent)
    ? "Edge"
    : /OPR\//.test(agent)
      ? "Opera"
      : /Firefox\//.test(agent)
        ? "Firefox"
        : /Chrome\//.test(agent)
          ? "Chrome"
          : /Safari\//.test(agent)
            ? "Safari"
            : /curl\//i.test(agent)
              ? "curl"
              : /python|httpx|node|playwright/i.test(agent)
                ? "A script"
                : "A browser"
  const system = /Windows/.test(agent)
    ? "Windows"
    : /Android/.test(agent)
      ? "Android"
      : /iPhone|iPad/.test(agent)
        ? "iOS"
        : /Mac OS X|Macintosh/.test(agent)
          ? "macOS"
          : /Linux/.test(agent)
            ? "Linux"
            : null
  return system ? `${browser} on ${system}` : browser
}

/** Seconds as "1.2s", "45s" or "3m 10s"; for medians and percentiles. */
export function seconds(value: number | null): string {
  if (value === null) return "—"
  if (value < 10) return `${value.toFixed(1)}s`
  return duration(value)
}

export const percent = (value: number | null) =>
  value === null ? "—" : `${Math.round(value * 100)}%`
