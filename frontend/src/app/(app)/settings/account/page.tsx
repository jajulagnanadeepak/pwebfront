import type { Metadata } from "next"

import { AccountView } from "./view"

export const metadata: Metadata = { title: "Account settings" }

export default function Page() {
  return <AccountView />
}
