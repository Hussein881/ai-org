import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, Outlet, useNavigate } from '@tanstack/react-router'
import {
  Activity,
  Bell,
  Building2,
  CalendarCheck,
  CircleUser,
  FileCheck,
  Gauge,
  Gavel,
  HeartPulse,
  House,
  ListChecks,
  Menu,
  Network,
  Newspaper,
  Puzzle,
  ScrollText,
  Settings,
  TriangleAlert,
  type LucideIcon,
} from 'lucide-react'
import { useState } from 'react'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { Sheet, SheetContent, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { WorkerControls } from '@/features/admin/WorkerControls'
import { FuelGauges } from '@/features/usage/FuelGauges'
import { AlertBell } from '@/features/alerts/AlertBell'
import { approvalsQuery } from '@/features/approvals/query'
import { ChatButton, ChatPanel, useChatOpen } from '@/features/chat/ChatPanel'
import { LiveProvider, useLive } from '@/features/live/LiveContext'
import { api, setCsrf } from '@/lib/api'

type NavItem = { to: string; label: string; icon: LucideIcon; exact?: boolean }
const NAV: NavItem[] = [
  { to: '/', label: 'Today', icon: House, exact: true },
  { to: '/org', label: 'Org chart', icon: Network },
  { to: '/activity', label: 'Activity', icon: Activity },
  { to: '/tasks', label: 'Tasks', icon: ListChecks },
  { to: '/approvals', label: 'Approvals', icon: Gavel },
  { to: '/briefings', label: 'Briefings', icon: Newspaper },
  { to: '/policies', label: 'Policies', icon: ScrollText },
  { to: '/departments', label: 'Departments', icon: Building2 },
  { to: '/skills', label: 'Skills', icon: Puzzle },
  { to: '/reviews', label: 'Weekly review', icon: CalendarCheck },
  { to: '/alerts', label: 'Alerts', icon: Bell },
  { to: '/failed', label: 'Failed', icon: TriangleAlert },
  { to: '/usage', label: 'Usage', icon: Gauge },
  { to: '/health', label: 'System health', icon: HeartPulse },
  { to: '/report', label: 'Final report', icon: FileCheck },
  { to: '/settings', label: 'Settings', icon: Settings },
]

function ConnDot() {
  const { conn } = useLive()
  return (
    <span role="status" className="flex items-center gap-1.5 px-1 text-xs text-muted-foreground">
      <span aria-hidden className={`size-2 rounded-full ${conn === 'live' ? 'bg-status-working' : 'bg-status-waiting'}`} />
      <span className="max-sm:sr-only">{conn === 'live' ? 'Live' : conn === 'connecting' ? 'Connecting' : 'Reconnecting'}</span>
    </span>
  )
}

const usePendingApprovals = () => useQuery(approvalsQuery('pending')).data?.length ?? 0

function NavLinks({ onNavigate }: { onNavigate?: () => void }) {
  const pending = usePendingApprovals()
  return (
    <ul className="space-y-0.5">
      {NAV.map(({ to, label, icon: Icon, exact }) => (
        <li key={to}>
          <Link
            to={to}
            activeOptions={{ exact: !!exact }}
            onClick={onNavigate}
            className="flex h-11 items-center gap-2.5 md:h-9 rounded-md px-2.5 text-sm text-muted-foreground transition-colors hover:bg-sidebar-accent/60 hover:text-foreground focus-visible:outline-2 focus-visible:outline-ring [&.active]:bg-sidebar-accent [&.active]:font-medium [&.active]:text-sidebar-accent-foreground"
          >
            <Icon className="size-4 shrink-0" aria-hidden />
            {label}
            {to === '/approvals' && pending > 0 && (
              <span className="ml-auto min-w-5 rounded-full bg-status-founder px-1.5 text-center text-xs leading-5 font-semibold text-background tabular-nums">
                {pending}
                <span className="sr-only"> waiting</span>
              </span>
            )}
          </Link>
        </li>
      ))}
    </ul>
  )
}

function Brand() {
  return <span className="text-[0.9375rem] font-semibold tracking-tight">AI Org</span>
}

function PhoneMenu() {
  const [open, setOpen] = useState(false)
  const pending = usePendingApprovals()
  return (
    <>
      <Button
        variant="ghost"
        size="icon"
        className="relative max-md:size-10 md:hidden"
        aria-label="Open menu"
        aria-description={pending > 0 ? `${pending} waiting for your approval` : undefined}
        onClick={() => setOpen(true)}
      >
        <Menu className="size-4" aria-hidden />
        {pending > 0 && <span aria-hidden className="absolute top-1.5 right-1.5 size-2 rounded-full bg-status-founder" />}
      </Button>
      <Sheet open={open} onOpenChange={setOpen}>
        <SheetContent side="left" className="w-64 bg-sidebar">
          <SheetHeader>
            <SheetTitle>AI Org</SheetTitle>
          </SheetHeader>
          <nav aria-label="Main" className="px-3">
            <NavLinks onNavigate={() => setOpen(false)} />
          </nav>
        </SheetContent>
      </Sheet>
    </>
  )
}

function UserMenu() {
  const qc = useQueryClient()
  const navigate = useNavigate()
  const session = useQuery({ queryKey: ['session'], queryFn: api.me })
  const [dark, setDark] = useState(() => document.documentElement.classList.contains('dark'))
  const logout = useMutation({
    mutationFn: api.logout,
    onSuccess: () => {
      qc.clear()
      void navigate({ to: '/login' })
    },
  })
  const setTheme = (next: boolean) => {
    document.documentElement.classList.toggle('dark', next)
    localStorage.setItem('theme', next ? 'dark' : 'light')
    setDark(next)
  }
  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        render={
          <Button variant="ghost" size="icon" className="max-md:size-10" aria-label="Account and theme">
            <CircleUser className="size-4" aria-hidden />
          </Button>
        }
      />
      <DropdownMenuContent align="end" className="w-56">
        <DropdownMenuGroup>
          {session.data && <DropdownMenuLabel className="truncate">{session.data.email}</DropdownMenuLabel>}
          <DropdownMenuCheckboxItem checked={dark} onCheckedChange={(v) => setTheme(v)}>
            Dark mode
          </DropdownMenuCheckboxItem>
        </DropdownMenuGroup>
        <DropdownMenuSeparator />
        <DropdownMenuItem onClick={() => logout.mutate()} disabled={logout.isPending}>
          Sign out
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

export function AppShell() {
  const session = useQuery({ queryKey: ['session'], queryFn: api.me })
  const [chatOpen, setChatOpen] = useChatOpen()
  if (session.data) setCsrf(session.data.csrf_token)
  return (
    <LiveProvider>
      <a
        href="#main"
        className="sr-only z-50 rounded-md bg-background px-3 py-2 text-sm font-medium focus:not-sr-only focus:fixed focus:top-2 focus:left-2"
      >
        Skip to main content
      </a>
      <div className="flex h-dvh bg-background text-foreground">
        <aside className="hidden w-56 shrink-0 flex-col border-r border-sidebar-border bg-sidebar md:flex">
          <div className="flex h-12 items-center px-5">
            <Brand />
          </div>
          <nav aria-label="Main" className="flex-1 overflow-y-auto px-3 py-2">
            <NavLinks />
          </nav>
        </aside>
        <div className="flex min-w-0 flex-1 flex-col">
          <header className="flex h-12 shrink-0 items-center gap-1 border-b px-2 sm:gap-2 md:px-5">
            <PhoneMenu />
            <span className="md:hidden">
              <Brand />
            </span>
            <div className="ml-auto flex items-center gap-1 sm:gap-2">
              <ConnDot />
              <WorkerControls />
              <FuelGauges />
              <ChatButton open={chatOpen} onToggle={() => setChatOpen(!chatOpen)} />
              <AlertBell />
              <UserMenu />
            </div>
          </header>
          <main id="main" tabIndex={-1} className="min-h-0 flex-1 focus:outline-none">
            <Outlet />
          </main>
        </div>
        <div data-slot="right-panel" className="contents">
          <ChatPanel open={chatOpen} onOpenChange={setChatOpen} />
        </div>
      </div>
    </LiveProvider>
  )
}
