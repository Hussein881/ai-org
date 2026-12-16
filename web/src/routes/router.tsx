import type { QueryClient } from '@tanstack/react-query'
import { createRootRouteWithContext, createRoute, createRouter, redirect } from '@tanstack/react-router'
import { api } from '@/lib/api'
import { AppShell } from '@/components/AppShell'
import { LoginPage } from './LoginPage'
import { TaskDetailPage } from '@/features/tasks/TaskDetailPage'
import { TasksPage } from '@/features/tasks/TasksPage'
import { OrgPage } from '@/features/org/OrgPage'
import { TodayPage } from '@/features/today/TodayPage'
import { DeadLetterPage } from '@/features/admin/DeadLetterPage'
import { BriefingsPage, BriefingDetailPage } from '@/features/briefings/BriefingsPage'
import { AlertsPage } from '@/features/alerts/AlertsPage'
import { SettingsPage } from '@/features/settings/SettingsPage'
import { EvidencePage } from '@/features/evidence/EvidencePage'
import { ApprovalsPage } from '@/features/approvals/ApprovalsPage'
import { PoliciesPage } from '@/features/policies/PoliciesPage'
import { ReviewsPage } from '@/features/reviews/ReviewsPage'
import { DepartmentsPage } from '@/features/departments/DepartmentsPage'
import { SkillsPage } from '@/features/skills/SkillsPage'
import { HealthPage } from '@/features/health/HealthPage'
import { ReportPage } from '@/features/report/ReportPage'
import { ActivityPage } from '@/features/activity/ActivityPage'
import { UsagePage } from '@/features/usage/UsagePage'

const root = createRootRouteWithContext<{ queryClient: QueryClient }>()()

export const sessionQuery = { queryKey: ['session'], queryFn: api.me }

const login = createRoute({ getParentRoute: () => root, path: '/login', component: LoginPage })

const shell = createRoute({
  getParentRoute: () => root,
  id: 'shell',
  component: AppShell,
  beforeLoad: async ({ context }) => {
    try {
      await context.queryClient.fetchQuery(sessionQuery)
    } catch {
      throw redirect({ to: '/login' })
    }
  },
})
const home = createRoute({ getParentRoute: () => shell, path: '/', component: TodayPage })
const org = createRoute({ getParentRoute: () => shell, path: '/org', component: OrgPage })
const activity = createRoute({ getParentRoute: () => shell, path: '/activity', component: ActivityPage })

const tasks = createRoute({ getParentRoute: () => shell, path: '/tasks', component: TasksPage })
const taskDetail = createRoute({ getParentRoute: () => shell, path: '/tasks/$taskId', component: TaskDetailPage })

const failedTasks = createRoute({ getParentRoute: () => shell, path: '/failed', component: DeadLetterPage })

const briefings = createRoute({ getParentRoute: () => shell, path: '/briefings', component: BriefingsPage })
const briefingDetail = createRoute({
  getParentRoute: () => shell,
  path: '/briefings/$briefingId',
  component: BriefingDetailPage,
})
const approvals = createRoute({ getParentRoute: () => shell, path: '/approvals', component: ApprovalsPage })
const policies = createRoute({ getParentRoute: () => shell, path: '/policies', component: PoliciesPage })
const departments = createRoute({ getParentRoute: () => shell, path: '/departments', component: DepartmentsPage })
const skills = createRoute({ getParentRoute: () => shell, path: '/skills', component: SkillsPage })
const health = createRoute({ getParentRoute: () => shell, path: '/health', component: HealthPage })
const report = createRoute({ getParentRoute: () => shell, path: '/report', component: ReportPage })
const usage = createRoute({ getParentRoute: () => shell, path: '/usage', component: UsagePage })
const reviews = createRoute({ getParentRoute: () => shell, path: '/reviews', component: ReviewsPage })
const reviewDetail = createRoute({ getParentRoute: () => shell, path: '/reviews/$reviewId', component: ReviewsPage }) // alert links
const alertsPage =createRoute({ getParentRoute: () => shell, path: '/alerts', component: AlertsPage })
const settings = createRoute({ getParentRoute: () => shell, path: '/settings', component: SettingsPage })
const evidence = createRoute({ getParentRoute: () => shell, path: '/evidence/$kind/$recordId', component: EvidencePage })

const routeTree = root.addChildren([
  login,
  shell.addChildren([home, org, activity, tasks, taskDetail, failedTasks, briefings, briefingDetail, alertsPage, settings, evidence, approvals, policies, reviews, reviewDetail, departments, skills, health, report, usage]),
])
export const router = createRouter({ routeTree, context: { queryClient: undefined! } })

declare module '@tanstack/react-router' {
  interface Register {
    router: typeof router
  }
}
