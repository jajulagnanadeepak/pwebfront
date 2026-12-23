import type { Metadata } from "next"

import { MonitoringView } from "./view"

export const metadata: Metadata = { title: "Monitoring" }

export default function Page() {
  return <MonitoringView />
}
