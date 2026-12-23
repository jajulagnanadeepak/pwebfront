"use client"

import { toast } from "sonner"

import { Code, Details } from "@/components/details"
import { AuditLog } from "@/components/admin/audit-log"
import { Confirm } from "@/components/forms/confirm"
import { EmptyState, PageHeader, Panel, QueryView, Section } from "@/components/states"
import { Time } from "@/components/time"
import { Button } from "@/components/ui/button"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import type { AdminUser, PlatformStatus, User } from "@/lib/api"
import { plural } from "@/lib/format"
import {
  useAdminStatus,
  useAdminUsers,
  useMe,
  usePlatformInfo,
  useSetUserActive,
} from "@/lib/queries"

function Status({ status }: { status: PlatformStatus }) {
  const info = usePlatformInfo()
  const setting = (value: string, variable: string) => (
    <span>
      {value} <span className="block text-xs text-muted-foreground">Set by {variable}</span>
    </span>
  )
  return (
    <Panel>
      <Details
        items={[
          ["Version", info.data?.version ?? "Loading"],
          [
            "Build workers",
            status.workers.length ? (
              <span key="workers">
                {status.workers.map((worker) => (
                  <span key={worker.id} className="block">
                    <Code>{worker.id}</Code>, {worker.running} of {worker.concurrency} running, seen{" "}
                    <Time iso={worker.last_seen_at} />
                  </span>
                ))}
              </span>
            ) : (
              "None running. Start one with docker compose up --detach worker."
            ),
          ],
          [
            "Hosting agents",
            status.hosting_agents.length ? (
              <span key="agents">
                {status.hosting_agents.map((agent) => (
                  <span key={agent.id} className="block">
                    <Code>{agent.id}</Code>, {plural(agent.routes, "address", "addresses")} and{" "}
                    {plural(agent.releases, "release")} served, seen{" "}
                    <Time iso={agent.last_seen_at} />
                    {agent.last_error && (
                      <span className="block text-failure">Last problem: {agent.last_error}</span>
                    )}
                  </span>
                ))}
              </span>
            ) : (
              "None running. Sites keep serving; changes apply once one runs: docker compose up --detach hosting."
            ),
          ],
          ["Live sites", plural(status.live_sites, "project")],
          [
            "Queue",
            `${plural(status.active_builds, "build")} running, ${plural(status.queued_deployments, "deployment")} waiting`,
          ],
          [
            "Limits per build",
            setting(
              `${status.build_limits.memory_mb} MB memory, ${status.build_limits.cpus} CPUs, ${status.build_limits.disk_mb} MB disk, ${Math.round(status.build_limits.timeout_seconds / 60)} min, ${status.build_limits.network_during_build ? "network while building" : "no network while building"}`,
              "PWEB_BUILD_*",
            ),
          ],
          [
            "GitHub App",
            setting(status.github_configured ? "Configured" : "Not configured", "PWEB_GITHUB_*"),
          ],
          ["PostgreSQL", status.database_version],
          ["Database schema", `Revision ${status.schema_revision}`],
          [
            "Encryption key",
            <span key="key">
              <Code>{status.encryption_key_id}</Code>
              <span className="block text-xs text-muted-foreground">
                {status.variables_on_old_keys
                  ? `${plural(status.variables_on_old_keys, "variable")} still on an older key. Run the rotate-keys command.`
                  : "A fingerprint, not the key. Every variable uses this key."}
              </span>
            </span>,
          ],
          ["Mode", setting(status.environment, "PWEB_ENVIRONMENT")],
          [
            "Sign-up",
            setting(status.registration_open ? "Open" : "Closed", "PWEB_ALLOW_REGISTRATION"),
          ],
          ["Session length", setting(plural(status.session_hours, "hour"), "PWEB_SESSION_HOURS")],
          [
            "Cookies over HTTPS only",
            setting(status.cookie_secure ? "Yes" : "No", "PWEB_COOKIE_SECURE"),
          ],
          [
            "Dashboard addresses",
            setting(status.allowed_origins.join(", "), "PWEB_ALLOWED_ORIGINS"),
          ],
          ["Website addresses", setting(`*.${status.sites_domain}`, "PWEB_SITES_DOMAIN")],
        ]}
      />
    </Panel>
  )
}

function Users({ users, me }: { users: AdminUser[]; me: User }) {
  const setActive = useSetUserActive()
  return (
    <Panel className="overflow-hidden">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead className="pl-4">Person</TableHead>
            <TableHead>Role</TableHead>
            <TableHead className="text-right">Projects</TableHead>
            <TableHead>Last login</TableHead>
            <TableHead className="pr-4 text-right">Access</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {users.map((user) => (
            <TableRow key={user.id}>
              <TableCell className="pl-4">
                {user.full_name}
                <span className="block text-xs text-muted-foreground">{user.email}</span>
              </TableCell>
              <TableCell>{user.role === "admin" ? "Administrator" : "Member"}</TableCell>
              <TableCell className="text-right tabular-nums">{user.project_count}</TableCell>
              <TableCell className="text-muted-foreground">
                {user.last_login_at ? <Time iso={user.last_login_at} /> : "Never"}
              </TableCell>
              <TableCell className="pr-4 text-right">
                {user.id === me.id ? (
                  <span className="text-muted-foreground">You</span>
                ) : (
                  <Confirm
                    trigger={
                      <Button variant="outline" size="sm">
                        {user.is_active ? "Disable" : "Enable"}
                      </Button>
                    }
                    title={`${user.is_active ? "Disable" : "Enable"} ${user.email}?`}
                    description={
                      user.is_active
                        ? "They are signed out at once and cannot log in. Their projects stay."
                        : "They can log in again with the same password."
                    }
                    action={user.is_active ? "Disable account" : "Enable account"}
                    onConfirm={async () => {
                      await setActive.mutateAsync({ id: user.id, is_active: !user.is_active })
                      toast.success(`Account ${user.is_active ? "disabled" : "enabled"}`)
                    }}
                  />
                )}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Panel>
  )
}

function Admin({ me }: { me: User }) {
  return (
    <>
      <Section
        title="Status and configuration"
        description="These come from the server's environment. Change them in .env, then restart."
      >
        <QueryView query={useAdminStatus()}>{(status) => <Status status={status} />}</QueryView>
      </Section>
      <Section title="People">
        <QueryView query={useAdminUsers()}>{(users) => <Users users={users} me={me} />}</QueryView>
      </Section>
      <Section
        title="Audit trail"
        description="Sign-ins and every change on this platform, newest first. Events stay when the account or project they name is deleted."
      >
        <AuditLog />
      </Section>
    </>
  )
}

export function PlatformView() {
  const me = useMe()
  return (
    <>
      <PageHeader title="Platform settings" />
      <QueryView query={me}>
        {(user) =>
          user.role === "admin" ? (
            <Admin me={user} />
          ) : (
            <EmptyState title="Only administrators can open this">
              The first account on the platform is its administrator.
            </EmptyState>
          )
        }
      </QueryView>
    </>
  )
}
