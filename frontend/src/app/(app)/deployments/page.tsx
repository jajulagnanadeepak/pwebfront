import type { Metadata } from "next"
import { Suspense } from "react"

import { LoadingRows } from "@/components/states"

import { DeploymentsView } from "./view"

export const metadata: Metadata = { title: "Deployments" }

export default function Page() {
  return (
    <Suspense fallback={<LoadingRows />}>
      <DeploymentsView />
    </Suspense>
  )
}
