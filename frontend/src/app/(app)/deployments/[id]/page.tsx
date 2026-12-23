import type { Metadata } from "next"

import { DeploymentView } from "./view"

export const metadata: Metadata = { title: "Deployment" }

export default function Page() {
  return <DeploymentView />
}
