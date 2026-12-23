import type { Metadata } from "next"

import { PlatformView } from "./view"

export const metadata: Metadata = { title: "Platform settings" }

export default function Page() {
  return <PlatformView />
}
