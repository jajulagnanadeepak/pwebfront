import { cookies } from "next/headers"
import Link from "next/link"

import { Logo } from "@/components/logo"
import { Button } from "@/components/ui/button"
import { SESSION_COOKIE } from "@/lib/session"

export async function PublicHeader() {
  const hasSession = (await cookies()).has(SESSION_COOKIE)
  return (
    <header className="sticky top-0 z-30 border-b bg-background">
      <div className="mx-auto flex max-w-6xl items-center justify-between gap-4 px-4 py-3 sm:px-8">
        <Link href="/" className="rounded-md text-sm">
          <Logo />
        </Link>
        <nav aria-label="Main" className="flex items-center gap-1">
          <Button variant="ghost" size="sm" className="hidden sm:inline-flex" asChild>
            <Link href="/docs">Documentation</Link>
          </Button>
          {hasSession ? (
            <Button size="sm" asChild>
              <Link href="/dashboard">Open dashboard</Link>
            </Button>
          ) : (
            <Button variant="outline" size="sm" asChild>
              <Link href="/login">Log in</Link>
            </Button>
          )}
        </nav>
      </div>
    </header>
  )
}
