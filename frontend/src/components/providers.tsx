"use client"

import { MutationCache, QueryCache, QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { ThemeProvider } from "next-themes"
import { useState, type ReactNode } from "react"

import { Toaster } from "@/components/ui/sonner"
import { TooltipProvider } from "@/components/ui/tooltip"
import { ApiError } from "@/lib/api"
import { isProtected, loginPath } from "@/lib/session"

/** A session can end while a page is open. Send the person to log in, then back here. */
function handleExpiredSession(error: unknown) {
  if (!(error instanceof ApiError) || error.code !== "not_authenticated") return
  const { pathname, search } = window.location
  if (isProtected(pathname)) window.location.assign(loginPath(pathname + search))
}

function createClient() {
  return new QueryClient({
    queryCache: new QueryCache({ onError: handleExpiredSession }),
    mutationCache: new MutationCache({ onError: handleExpiredSession }),
    defaultOptions: {
      queries: {
        staleTime: 15_000,
        // Client errors will not fix themselves, so only retry when the server had trouble.
        retry: (count, error) =>
          count < 2 && !(error instanceof ApiError && error.status >= 400 && error.status < 500),
      },
    },
  })
}

export function Providers({ children }: { children: ReactNode }) {
  const [client] = useState(createClient)
  return (
    <ThemeProvider attribute="class" defaultTheme="dark" enableSystem disableTransitionOnChange>
      <QueryClientProvider client={client}>
        <TooltipProvider>{children}</TooltipProvider>
        <Toaster position="bottom-right" />
      </QueryClientProvider>
    </ThemeProvider>
  )
}
