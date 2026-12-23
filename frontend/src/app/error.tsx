"use client"

import { useEffect } from "react"

import { Button } from "@/components/ui/button"

export default function ErrorPage({ error, reset }: { error: Error; reset: () => void }) {
  useEffect(() => console.error(error), [error])
  return (
    <main
      id="main"
      className="mx-auto flex min-h-dvh max-w-xl flex-col items-start justify-center gap-5 px-6"
    >
      <h1 className="text-3xl">This page stopped working</h1>
      <p className="text-muted-foreground">
        Your data is safe. Reload the page, and check the browser console if it happens again.
      </p>
      <Button onClick={reset}>Reload the page</Button>
    </main>
  )
}
