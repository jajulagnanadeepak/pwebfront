import type { Metadata } from "next"

import { LogsView } from "./view"

export const metadata: Metadata = { title: "Build logs" }

export default function Page() {
  return <LogsView />
}
