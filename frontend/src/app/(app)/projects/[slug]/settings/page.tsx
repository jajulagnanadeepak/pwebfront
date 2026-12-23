import type { Metadata } from "next"

import { SettingsView } from "./view"

export const metadata: Metadata = { title: "Project settings" }

export default function Page() {
  return <SettingsView />
}
