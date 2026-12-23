import type { Metadata } from "next"

import { NewProjectView } from "./view"

export const metadata: Metadata = { title: "New project" }

export default function Page() {
  return <NewProjectView />
}
