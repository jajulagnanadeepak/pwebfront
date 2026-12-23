import type { Metadata } from "next"

import { VariablesView } from "./view"

export const metadata: Metadata = { title: "Environment variables" }

export default function Page() {
  return <VariablesView />
}
