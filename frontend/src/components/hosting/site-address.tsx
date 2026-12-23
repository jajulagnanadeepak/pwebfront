import { ExternalLink } from "lucide-react"

import { CopyButton } from "@/components/copy-button"
import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"

/** An address a site is served at, with Visit and Copy. */
export function SiteAddress({
  url,
  label = "Visit website",
  className,
}: {
  url: string
  label?: string
  className?: string
}) {
  return (
    <span className={cn("flex min-w-0 flex-wrap items-center gap-1", className)}>
      <a
        href={url}
        target="_blank"
        rel="noreferrer"
        className="min-w-0 font-mono text-sm break-all link"
      >
        {url}
      </a>
      <CopyButton text={url} label={`Copy ${url}`} />
      <Button variant="ghost" size="icon-sm" asChild>
        <a href={url} target="_blank" rel="noreferrer" aria-label={`${label}: ${url}`}>
          <ExternalLink />
        </a>
      </Button>
    </span>
  )
}

/** The plain-HTTP fallback for local addresses, whose HTTPS certificate is self-made. */
export function HttpFallback({ url }: { url: string }) {
  return (
    <p className="text-xs text-muted-foreground">
      This address works on this computer only. If the browser warns about the certificate, use{" "}
      <a href={url} target="_blank" rel="noreferrer" className="font-mono link">
        {url}
      </a>{" "}
      or trust the local certificate authority (see the hosting guide).
    </p>
  )
}
