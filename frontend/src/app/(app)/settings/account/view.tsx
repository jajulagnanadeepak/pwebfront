"use client"

import { zodResolver } from "@hookform/resolvers/zod"
import { useTheme } from "next-themes"
import { useState } from "react"
import { useForm } from "react-hook-form"
import { toast } from "sonner"

import { Field, showFormError } from "@/components/forms/field"
import { SimpleSelect } from "@/components/forms/simple-select"
import { TextField } from "@/components/projects/fields"
import { ConnectGitHub, GitHubReturn } from "@/components/projects/github-source"
import { Confirm } from "@/components/forms/confirm"
import { LoadingRows, PageHeader, Panel, QueryView, Section } from "@/components/states"
import { Time } from "@/components/time"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Skeleton } from "@/components/ui/skeleton"
import { useMounted } from "@/hooks/use-mounted"
import { api, errorMessage, type User } from "@/lib/api"
import { describeAgent } from "@/lib/format"
import {
  useChangePassword,
  useDisconnectGitHub,
  useGitHubStatus,
  useMe,
  useEndSession,
  useRevokeSessions,
  useSessions,
  useUpdateProfile,
} from "@/lib/queries"
import { passwordSchema, profileSchema, type PasswordForm, type ProfileForm } from "@/lib/schemas"

function Profile({ user }: { user: User }) {
  const update = useUpdateProfile()
  const form = useForm<ProfileForm>({
    resolver: zodResolver(profileSchema),
    defaultValues: { full_name: user.full_name },
  })

  async function submit({ full_name }: ProfileForm) {
    try {
      const saved = await update.mutateAsync(full_name)
      form.reset({ full_name: saved.full_name })
      toast.success("Profile saved")
    } catch (error) {
      showFormError(form, error)
    }
  }

  return (
    <Panel className="p-5 sm:p-6">
      <form onSubmit={form.handleSubmit(submit)} noValidate className="space-y-5">
        <TextField form={form} name="full_name" label="Name" autoComplete="name" />
        <Field label="Email" hint="You log in with this address. It cannot be changed yet.">
          {(control) => <Input {...control} value={user.email} readOnly className="bg-muted" />}
        </Field>
        <Button type="submit" disabled={update.isPending || !form.formState.isDirty}>
          Save profile
        </Button>
      </form>
    </Panel>
  )
}

function Password() {
  const change = useChangePassword()
  const form = useForm<PasswordForm>({
    resolver: zodResolver(passwordSchema),
    defaultValues: { current_password: "", new_password: "", confirm_password: "" },
  })

  async function submit({ current_password, new_password }: PasswordForm) {
    try {
      await change.mutateAsync({ current_password, new_password })
      form.reset()
      toast.success("Password changed")
    } catch (error) {
      showFormError(form, error)
    }
  }

  return (
    <Panel className="p-5 sm:p-6">
      <form onSubmit={form.handleSubmit(submit)} noValidate className="space-y-5">
        <TextField
          form={form}
          name="current_password"
          label="Current password"
          type="password"
          autoComplete="current-password"
        />
        <TextField
          form={form}
          name="new_password"
          label="New password"
          type="password"
          autoComplete="new-password"
          hint="At least 10 characters."
        />
        <TextField
          form={form}
          name="confirm_password"
          label="Repeat the new password"
          type="password"
          autoComplete="new-password"
        />
        <Button type="submit" disabled={change.isPending}>
          Change password
        </Button>
      </form>
    </Panel>
  )
}

function Appearance() {
  const { theme, setTheme } = useTheme()
  if (!useMounted()) return <Skeleton className="h-9 w-48" />
  return (
    <SimpleSelect
      aria-label="Theme"
      className="w-48"
      value={theme ?? "dark"}
      onChange={setTheme}
      options={[
        { value: "dark", label: "Dark" },
        { value: "light", label: "Light" },
        { value: "system", label: "Match system" },
      ]}
    />
  )
}

function Sessions() {
  const sessions = useSessions()
  const revoke = useRevokeSessions()
  const end = useEndSession()
  return (
    <QueryView query={sessions} loading={<LoadingRows rows={2} label="Loading sessions" />}>
      {(items) => (
        <div className="space-y-4">
          <Panel>
            <ul className="divide-y">
              {items.map((session) => (
                <li
                  key={session.id}
                  className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 px-4 py-3"
                >
                  <div className="min-w-0 space-y-0.5 text-sm">
                    <p className="flex flex-wrap items-center gap-2 font-medium">
                      {describeAgent(session.user_agent)}
                      {session.current && <Badge variant="secondary">This browser</Badge>}
                    </p>
                    <p className="text-xs text-muted-foreground">
                      {session.ip_address ?? "Unknown address"} · signed in{" "}
                      <Time iso={session.created_at} /> · last active{" "}
                      <Time iso={session.last_seen_at} />
                    </p>
                  </div>
                  {!session.current && (
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={end.isPending}
                      onClick={() =>
                        end.mutate(session.id, {
                          onSuccess: () => toast.success("Signed out that session"),
                          onError: (error) => toast.error(errorMessage(error)),
                        })
                      }
                    >
                      Sign out
                    </Button>
                  )}
                </li>
              ))}
            </ul>
          </Panel>
          {items.length > 1 && (
            <Button
              variant="outline"
              disabled={revoke.isPending}
              onClick={() =>
                revoke.mutate(undefined, {
                  onSuccess: () => toast.success("Other sessions signed out"),
                  onError: (error) => toast.error(errorMessage(error)),
                })
              }
            >
              Sign out all other sessions
            </Button>
          )}
        </div>
      )}
    </QueryView>
  )
}

function DeleteAccount() {
  const [password, setPassword] = useState("")
  const [error, setError] = useState<string>()
  const [pending, setPending] = useState(false)

  async function remove() {
    setPending(true)
    try {
      await api("/users/me/delete", { method: "POST", body: { password } })
      // A full load drops everything the deleted account had in memory.
      // eslint-disable-next-line @next/next/no-location-assign-relative-destination
      window.location.assign("/")
    } catch (caught) {
      setError(errorMessage(caught))
      setPending(false)
    }
  }

  return (
    <Dialog
      onOpenChange={() => {
        setPassword("")
        setError(undefined)
      }}
    >
      <DialogTrigger asChild>
        <Button variant="destructive">Delete account</Button>
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Delete your account?</DialogTitle>
          <DialogDescription>
            This also deletes all your projects and their history. It cannot be undone.
          </DialogDescription>
        </DialogHeader>
        <form
          className="space-y-5"
          onSubmit={(event) => {
            event.preventDefault()
            void remove()
          }}
        >
          <Field label="Your password" error={error}>
            {(control) => (
              <Input
                {...control}
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
              />
            )}
          </Field>
          <DialogFooter>
            <Button type="submit" variant="destructive" disabled={pending || !password}>
              Delete account
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

function GitHub() {
  const status = useGitHubStatus()
  const disconnect = useDisconnectGitHub()
  return (
    <QueryView query={status}>
      {(github) =>
        !github.configured ? (
          <p className="max-w-prose text-sm text-muted-foreground">
            This platform has no GitHub App, so only public repositories can be deployed. An
            administrator can add one; see docs/DEPLOYMENT_ENGINE.md.
          </p>
        ) : github.connected ? (
          <Panel className="flex flex-wrap items-center justify-between gap-3 p-4 text-sm">
            <p>
              Connected as <strong className="font-medium">{github.login}</strong>. Builds read
              private repositories with short-lived, read-only tokens. Your GitHub password is never
              asked for.
            </p>
            <div className="flex flex-wrap gap-2">
              {github.install_url && (
                <Button variant="outline" asChild>
                  <a href={github.install_url} target="_blank" rel="noreferrer">
                    Choose repositories
                  </a>
                </Button>
              )}
              <Confirm
                trigger={<Button variant="outline">Disconnect</Button>}
                title="Disconnect GitHub?"
                description="The app's access for your account is revoked on GitHub. Deploying a private repository needs a new connection."
                action="Disconnect"
                onConfirm={async () => {
                  await disconnect.mutateAsync(undefined)
                  toast.success("GitHub disconnected")
                }}
              />
            </div>
          </Panel>
        ) : (
          <Panel className="flex flex-wrap items-center justify-between gap-3 p-4 text-sm">
            <p className="max-w-prose">
              Connect to pick repositories from a list and to deploy private ones. You sign in on
              GitHub; this platform never sees your password.
            </p>
            <ConnectGitHub next="/settings/account">Connect GitHub</ConnectGitHub>
          </Panel>
        )
      }
    </QueryView>
  )
}

export function AccountView() {
  return (
    <>
      <GitHubReturn />
      <PageHeader title="Account settings" />
      <QueryView query={useMe()}>
        {(user) => (
          <div className="max-w-2xl space-y-10">
            <Section title="Profile">
              <Profile user={user} />
            </Section>
            <Section title="GitHub">
              <GitHub />
            </Section>
            <Section title="Appearance" description="Saved in this browser.">
              <Appearance />
            </Section>
            <Section title="Password" description="Changing it signs out every other session.">
              <Password />
            </Section>
            <Section
              title="Sessions"
              description="Browsers signed in to this account. Signing one out ends it on the server at once, even if someone copied its cookie."
            >
              <Sessions />
            </Section>
            <Section title="Delete account" description="Removes the account and all its projects.">
              <DeleteAccount />
            </Section>
          </div>
        )}
      </QueryView>
    </>
  )
}
