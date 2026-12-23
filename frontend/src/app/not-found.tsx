import Link from "next/link"

import { Button } from "@/components/ui/button"

export default function NotFound() {
  return (
    <main
      id="main"
      className="mx-auto flex min-h-dvh max-w-xl flex-col items-start justify-center gap-5 px-6"
    >
      <h1 className="text-3xl">There is no page at this address</h1>
      <p className="text-muted-foreground">The link may be old, or the address may have a typo.</p>
      <Button asChild>
        <Link href="/">Go to the home page</Link>
      </Button>
    </main>
  )
}
