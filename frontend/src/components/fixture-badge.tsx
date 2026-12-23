import { Badge } from "@/components/ui/badge"

/** Marks rows that the development seed command made. They never came from a build. */
export function FixtureBadge() {
  return (
    <Badge variant="outline" title="Made by the development seed command. No build ran.">
      Sample data
    </Badge>
  )
}
