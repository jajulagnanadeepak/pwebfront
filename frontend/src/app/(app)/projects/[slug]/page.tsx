import type { Metadata } from "next"

import { ProjectView } from "./view"

export const metadata: Metadata = { title: "Project" }

export default function Page() {
  return <ProjectView />
}
