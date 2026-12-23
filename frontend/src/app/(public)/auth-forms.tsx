"use client"

import { zodResolver } from "@hookform/resolvers/zod"
import Link from "next/link"
import { useSearchParams } from "next/navigation"
import { useState, type ReactNode } from "react"
import { useForm } from "react-hook-form"

import { showFormError } from "@/components/forms/field"
import { TextField } from "@/components/projects/fields"
import { Button } from "@/components/ui/button"
import { api, ApiError, type User } from "@/lib/api"
import { usePlatformInfo } from "@/lib/queries"
import { loginSchema, signUpSchema, type LoginForm, type SignUpForm } from "@/lib/schemas"
import { safeNext } from "@/lib/session"

function AuthFrame({
  title,
  intro,
  footer,
  children,
}: {
  title: string
  intro?: string
  footer: ReactNode
  children: ReactNode
}) {
  return (
    <div className="mx-auto w-full max-w-sm px-4 py-16 sm:py-24">
      <h1 className="text-2xl">{title}</h1>
      {intro && <p className="mt-2 text-sm text-muted-foreground">{intro}</p>}
      <div className="mt-8">{children}</div>
      <p className="mt-8 text-sm text-muted-foreground">{footer}</p>
    </div>
  )
}

/** A full page load, so that nothing cached before the login is reused. */
const enter = (next: string | null) => window.location.assign(safeNext(next))

export function LoginView() {
  const params = useSearchParams()
  const [problem, setProblem] = useState<string>()
  const form = useForm<LoginForm>({
    resolver: zodResolver(loginSchema),
    defaultValues: { email: "", password: "" },
  })

  async function submit(values: LoginForm) {
    setProblem(undefined)
    try {
      await api<User>("/auth/login", { method: "POST", body: values })
      enter(params.get("next"))
    } catch (error) {
      if (error instanceof ApiError && Object.keys(error.fields).length === 0) {
        setProblem(error.message)
      } else {
        showFormError(form, error)
      }
    }
  }

  return (
    <AuthFrame
      title="Log in"
      footer={
        <>
          No account yet?{" "}
          <Link href="/signup" className="link">
            Create one
          </Link>
          . Forgot your password? The{" "}
          <Link href="/docs#commands" className="link">
            reset-password command
          </Link>{" "}
          sets a new one.
        </>
      }
    >
      <form onSubmit={form.handleSubmit(submit)} noValidate className="space-y-5">
        <TextField form={form} name="email" label="Email" type="email" autoComplete="email" />
        <TextField
          form={form}
          name="password"
          label="Password"
          type="password"
          autoComplete="current-password"
        />
        {problem && (
          <p role="alert" className="text-sm text-destructive">
            {problem}
          </p>
        )}
        <Button type="submit" className="w-full" disabled={form.formState.isSubmitting}>
          Log in
        </Button>
      </form>
    </AuthFrame>
  )
}

export function SignUpView() {
  const { data: info } = usePlatformInfo()
  const form = useForm<SignUpForm>({
    resolver: zodResolver(signUpSchema),
    defaultValues: { full_name: "", email: "", password: "" },
  })

  async function submit(values: SignUpForm) {
    try {
      await api<User>("/auth/signup", { method: "POST", body: values })
      enter(null)
    } catch (error) {
      showFormError(form, error)
    }
  }

  const footer = (
    <>
      Already have an account?{" "}
      <Link href="/login" className="link">
        Log in
      </Link>
      .
    </>
  )
  if (info && !info.registration_open) {
    return (
      <AuthFrame title="Sign-up is turned off" footer={footer}>
        <p className="text-sm">Ask the administrator of this platform to open it.</p>
      </AuthFrame>
    )
  }
  return (
    <AuthFrame
      title="Create your account"
      intro={
        info?.needs_first_account
          ? "This is the first account, so it becomes the platform's administrator."
          : undefined
      }
      footer={footer}
    >
      <form onSubmit={form.handleSubmit(submit)} noValidate className="space-y-5">
        <TextField form={form} name="full_name" label="Name" autoComplete="name" />
        <TextField form={form} name="email" label="Email" type="email" autoComplete="email" />
        <TextField
          form={form}
          name="password"
          label="Password"
          type="password"
          autoComplete="new-password"
          hint="At least 10 characters."
        />
        <Button type="submit" className="w-full" disabled={form.formState.isSubmitting}>
          Create account
        </Button>
      </form>
    </AuthFrame>
  )
}
