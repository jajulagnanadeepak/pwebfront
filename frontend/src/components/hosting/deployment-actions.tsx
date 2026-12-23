"use client"

import { RotateCcw, Rocket } from "lucide-react"
import { toast } from "sonner"

import { Confirm } from "@/components/forms/confirm"
import { Button } from "@/components/ui/button"
import { type Deployment, errorMessage } from "@/lib/api"
import {
  useActivate,
  useDeleteArtifact,
  usePublish,
  useRedeploy,
  useUnpublish,
} from "@/lib/queries"

/** Whether production can switch to this deployment now, and what to call that. */
export function switchKind(
  deployment: Deployment,
  liveNumber: number | null,
): "promote" | "rollback" | null {
  if (deployment.is_live || deployment.project.is_fixture) return null
  if (deployment.status !== "ready" || deployment.environment !== "production") return null
  if (deployment.release_status !== "available") return null
  return liveNumber !== null && deployment.number < liveNumber ? "rollback" : "promote"
}

/** Make live or roll back, with a confirmation that says what changes. */
export function SwitchButton({
  deployment,
  liveNumber,
  size = "default",
}: {
  deployment: Deployment
  liveNumber: number | null
  size?: "default" | "sm"
}) {
  const activate = useActivate(deployment.project.slug)
  const kind = switchKind(deployment, liveNumber)
  if (kind === null) return null
  const rollback = kind === "rollback"
  return (
    <Confirm
      tone="default"
      trigger={
        <Button variant={rollback ? "outline" : "default"} size={size}>
          {rollback ? <RotateCcw aria-hidden="true" /> : <Rocket aria-hidden="true" />}
          {rollback ? "Roll back" : "Make live"}
        </Button>
      }
      title={
        rollback
          ? `Roll back to deployment ${deployment.number}?`
          : `Make deployment ${deployment.number} live?`
      }
      description={
        rollback
          ? `Visitors get deployment ${deployment.number} within seconds, in one atomic switch. Automatic publishing pauses, so the next push does not undo the rollback; turn it back on in Settings. Deployment ${liveNumber} stays available.`
          : "Visitors get this deployment within seconds, in one atomic switch. The current one stays available for rollback."
      }
      action={rollback ? "Roll back" : "Make live"}
      onConfirm={async () => {
        await activate.mutateAsync(deployment.id)
        toast.success(
          rollback
            ? `Rolled back to deployment ${deployment.number}`
            : `Deployment ${deployment.number} is live`,
        )
      }}
    />
  )
}

/** Every hosting action for one deployment, for its own page. */
export function DeploymentActions({
  deployment,
  liveNumber,
}: {
  deployment: Deployment
  liveNumber: number | null
}) {
  const slug = deployment.project.slug
  const publish = usePublish(slug)
  const unpublish = useUnpublish(slug)
  const remove = useDeleteArtifact(slug)
  const redeploy = useRedeploy(slug)
  const ready = deployment.status === "ready" && !deployment.project.is_fixture
  if (!ready) return null
  const restorable =
    deployment.release_status === "removed" || deployment.release_status === "failed"
  const hasFiles = deployment.release_status !== "removed"

  function run(action: () => Promise<unknown>, done: string) {
    action().then(
      () => toast.success(done),
      (error: unknown) => toast.error(errorMessage(error)),
    )
  }

  return (
    <div className="flex flex-wrap gap-2">
      <SwitchButton deployment={deployment} liveNumber={liveNumber} />
      {!deployment.is_live && deployment.is_published && (
        <Button
          variant="outline"
          disabled={unpublish.isPending}
          onClick={() =>
            run(
              () => unpublish.mutateAsync(deployment.id),
              `Deployment ${deployment.number} unpublished`,
            )
          }
        >
          Unpublish
        </Button>
      )}
      {!deployment.is_published && (deployment.release_status === "available" || restorable) && (
        <Button
          variant="outline"
          disabled={publish.isPending}
          onClick={() =>
            run(
              () => publish.mutateAsync(deployment.id),
              restorable
                ? `Restoring the files of deployment ${deployment.number}`
                : `Deployment ${deployment.number} published`,
            )
          }
        >
          {restorable ? "Publish again" : "Publish"}
        </Button>
      )}
      {deployment.commit_sha && deployment.trigger !== "local" && (
        <Button
          variant="outline"
          disabled={redeploy.isPending}
          onClick={() => run(() => redeploy.mutateAsync(deployment.id), "Redeploy queued")}
        >
          Redeploy this commit
        </Button>
      )}
      {!deployment.is_live && hasFiles && (
        <Confirm
          trigger={<Button variant="outline">Delete files</Button>}
          title={`Delete the files of deployment ${deployment.number}?`}
          description="Its artifact and its published copy are removed, so it can no longer be served or rolled back to. Its record and build log stay. The live deployment can never be deleted."
          action="Delete files"
          onConfirm={async () => {
            await remove.mutateAsync(deployment.id)
            toast.success(`Files of deployment ${deployment.number} deleted`)
          }}
        />
      )}
    </div>
  )
}
