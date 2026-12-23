import type { Metadata } from "next"
import { Suspense } from "react"

import { LoginView } from "../auth-forms"

export const metadata: Metadata = { title: "Log in" }

export default function LoginPage() {
  return (
    <Suspense>
      <LoginView />
    </Suspense>
  )
}
