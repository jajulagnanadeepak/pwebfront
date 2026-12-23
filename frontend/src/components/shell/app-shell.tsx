"use client"

import { useQueryClient } from "@tanstack/react-query"
import {
  Activity,
  BookOpen,
  ChartNoAxesColumn,
  ChevronsUpDown,
  LayoutDashboard,
  Menu,
  Moon,
  PanelsTopLeft,
  Rocket,
  Search,
  Sun,
  type LucideIcon,
} from "lucide-react"
import Link from "next/link"
import { usePathname } from "next/navigation"
import { useTheme } from "next-themes"
import { useCallback, useState, type ReactNode } from "react"
import { toast } from "sonner"

import { Logo } from "@/components/logo"
import { CommandMenu, useCommandShortcut } from "@/components/shell/command-menu"
import { ThemeSubmenu } from "@/components/theme-menu"
import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Sheet, SheetContent, SheetTitle, SheetTrigger } from "@/components/ui/sheet"
import { api, errorMessage } from "@/lib/api"
import { useHealth, useMe } from "@/lib/queries"
import { cn } from "@/lib/utils"

const NAV: { href: string; label: string; icon: LucideIcon; admin?: boolean }[] = [
  { href: "/dashboard", label: "Overview", icon: LayoutDashboard },
  { href: "/projects", label: "Projects", icon: PanelsTopLeft },
  { href: "/deployments", label: "Deployments", icon: Rocket },
  { href: "/analytics", label: "Analytics", icon: ChartNoAxesColumn },
  { href: "/monitoring", label: "Monitoring", icon: Activity, admin: true },
  { href: "/docs", label: "Documentation", icon: BookOpen },
]

function NavLinks({ onNavigate }: { onNavigate?: () => void }) {
  const pathname = usePathname()
  const { data: user } = useMe()
  const items = NAV.filter((item) => !item.admin || user?.role === "admin")
  return (
    <nav aria-label="Main">
      <ul className="space-y-0.5">
        {items.map(({ href, label, icon: Icon }) => {
          const active = pathname === href || pathname.startsWith(`${href}/`)
          return (
            <li key={href}>
              <Link
                href={href}
                onClick={onNavigate}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "flex items-center gap-3 rounded-md px-3 py-2 text-sm",
                  active
                    ? "bg-accent font-medium"
                    : "text-muted-foreground hover:bg-accent/60 hover:text-foreground",
                )}
              >
                <Icon className={cn("size-4", active && "text-link")} aria-hidden="true" />
                {label}
              </Link>
            </li>
          )
        })}
      </ul>
    </nav>
  )
}

function UserMenu({ onNavigate }: { onNavigate?: () => void }) {
  const { data: user } = useMe()
  const client = useQueryClient()

  async function logOut() {
    try {
      await api("/auth/logout", { method: "POST" })
    } catch (error) {
      toast.error(errorMessage(error))
      return
    }
    client.clear()
    // A full load drops everything the previous session had in memory.
    // eslint-disable-next-line @next/next/no-location-assign-relative-destination
    window.location.assign("/login")
  }

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" className="h-auto w-full justify-between px-3 py-2 text-left">
          <span className="min-w-0">
            <span className="block truncate">{user?.full_name ?? "Account"}</span>
            <span className="block truncate text-xs font-normal text-muted-foreground">
              {user?.email}
            </span>
          </span>
          <ChevronsUpDown className="text-muted-foreground" aria-hidden="true" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="w-56">
        <DropdownMenuItem asChild>
          <Link href="/settings/account" onClick={onNavigate}>
            Account settings
          </Link>
        </DropdownMenuItem>
        {user?.role === "admin" && (
          <DropdownMenuItem asChild>
            <Link href="/settings/platform" onClick={onNavigate}>
              Platform settings
            </Link>
          </DropdownMenuItem>
        )}
        <ThemeSubmenu />
        <DropdownMenuSeparator />
        <DropdownMenuItem onSelect={() => void logOut()}>Log out</DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

const HEALTH_TEXT = {
  ok: { label: "All systems working", dot: "bg-success" },
  degraded: { label: "Some services need attention", dot: "bg-warning" },
  down: { label: "Platform unavailable", dot: "bg-failure" },
} as const

/** A dot and a few words from /api/health. Administrators can open the details. */
function HealthIndicator({ onNavigate }: { onNavigate?: () => void }) {
  const health = useHealth()
  const { data: user } = useMe()
  const status = health.data?.status ?? (health.isError ? "down" : null)
  if (status === null) return null
  const text = HEALTH_TEXT[status]
  const content = (
    <>
      <span className={cn("size-2 shrink-0 rounded-full", text.dot)} aria-hidden="true" />
      <span className="truncate">{text.label}</span>
    </>
  )
  const className = "flex items-center gap-2 rounded-md px-3 py-1.5 text-xs text-muted-foreground"
  return user?.role === "admin" ? (
    <Link
      href="/monitoring"
      onClick={onNavigate}
      className={cn(className, "hover:bg-accent/60 hover:text-foreground")}
    >
      {content}
    </Link>
  ) : (
    <p className={className} role="status">
      {content}
    </p>
  )
}

function ThemeToggle() {
  const { resolvedTheme, setTheme } = useTheme()
  const dark = resolvedTheme !== "light"
  return (
    <Button
      variant="ghost"
      size="icon"
      aria-label={dark ? "Switch to light theme" : "Switch to dark theme"}
      title={dark ? "Light theme" : "Dark theme"}
      onClick={() => setTheme(dark ? "light" : "dark")}
    >
      {dark ? <Sun aria-hidden="true" /> : <Moon aria-hidden="true" />}
    </Button>
  )
}

function SearchButton({ onClick }: { onClick: () => void }) {
  return (
    <Button
      variant="outline"
      className="h-9 w-full justify-between px-3 font-normal text-muted-foreground"
      onClick={onClick}
    >
      <span className="flex items-center gap-2">
        <Search aria-hidden="true" />
        Search
      </span>
      <kbd className="rounded border bg-muted px-1.5 font-mono text-[0.65rem]">Ctrl K</kbd>
    </Button>
  )
}

export function AppShell({ children }: { children: ReactNode }) {
  const [menuOpen, setMenuOpen] = useState(false)
  const [commandOpen, setCommandOpen] = useState(false)
  const close = () => setMenuOpen(false)
  const openCommands = useCallback(() => setCommandOpen(true), [])
  useCommandShortcut(openCommands)

  return (
    <div className="lg:grid lg:grid-cols-[15rem_minmax(0,1fr)]">
      <aside className="sticky top-0 hidden h-dvh flex-col gap-5 border-r bg-surface p-3 lg:flex">
        <Link href="/dashboard" className="rounded-md px-3 pt-2 text-sm">
          <Logo />
        </Link>
        <SearchButton onClick={openCommands} />
        <div className="flex-1 overflow-y-auto">
          <NavLinks />
        </div>
        <div className="space-y-1">
          <HealthIndicator />
          <div className="flex items-center gap-1">
            <div className="min-w-0 flex-1">
              <UserMenu />
            </div>
            <ThemeToggle />
          </div>
        </div>
      </aside>

      <header className="sticky top-0 z-30 flex items-center justify-between border-b bg-surface px-4 py-2 lg:hidden">
        <Link href="/dashboard" className="rounded-md text-sm">
          <Logo />
        </Link>
        <div className="flex items-center gap-1">
          <Button variant="ghost" size="icon" aria-label="Search" onClick={openCommands}>
            <Search />
          </Button>
          <ThemeToggle />
          <Sheet open={menuOpen} onOpenChange={setMenuOpen}>
            <SheetTrigger asChild>
              <Button variant="ghost" size="icon" aria-label="Open menu">
                <Menu />
              </Button>
            </SheetTrigger>
            <SheetContent side="left" className="w-72 p-3" aria-describedby={undefined}>
              <SheetTitle className="px-3 pt-2 text-sm">
                <Logo />
              </SheetTitle>
              <div className="flex-1">
                <NavLinks onNavigate={close} />
              </div>
              <HealthIndicator onNavigate={close} />
              <UserMenu onNavigate={close} />
            </SheetContent>
          </Sheet>
        </div>
      </header>

      <CommandMenu open={commandOpen} onOpenChange={setCommandOpen} />
      <main id="main" className="min-w-0 px-4 py-8 sm:px-8 lg:px-10 lg:py-10">
        <div className="max-w-6xl space-y-10">{children}</div>
      </main>
    </div>
  )
}
