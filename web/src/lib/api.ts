import type { components } from '@/lib/api-types'

export type Role = components['schemas']['RoleOut']
export type RoleDetail = components['schemas']['RoleDetail']
export type RoleActivity = components['schemas']['RoleActivity']
export type Task = components['schemas']['TaskOut']
export type TaskDetail = components['schemas']['TaskDetail']
export type OrgEvent = components['schemas']['EventOut']
export type ThreadMessage = components['schemas']['ThreadMessage']
export type RoleWorkspace = components['schemas']['RoleWorkspace']
export type WorkItem = components['schemas']['WorkItem']
export type PlanItem = components['schemas']['PlanItem']
export type FileTouch = components['schemas']['FileTouch']
export type CodeChange = components['schemas']['CodeChange']
export type WorkspaceMessage = components['schemas']['WorkspaceMessage']
/** How many messages a chat bubble shows; it fetches one more to know whether there are more. */
export const THREAD_LIMIT = 12
export type UsageOut = components['schemas']['UsageOut']
export type ProviderGauge = components['schemas']['ProviderGauge']
export type Session = components['schemas']['SessionOut']
export type AdminStatus = components['schemas']['AdminStatus']
export type DeadLetter = components['schemas']['DeadLetter']
export type Constitution = components['schemas']['ConstitutionOut']
export type ConstitutionVersion = components['schemas']['ConstitutionVersionOut']
export type NotifySettings = components['schemas']['NotifySettings']
export type Briefing = components['schemas']['BriefingOut']
export type BriefingDetail = components['schemas']['BriefingDetail']
export type AlertItem = components['schemas']['AlertOut']
export type AlertList = components['schemas']['AlertList']
export type Evidence = components['schemas']['EvidenceOut']
export type ChatMessage = components['schemas']['ChatMessageOut']
export type ChatPosted = components['schemas']['ChatPosted']
export type Approval = components['schemas']['ApprovalOut']
export type ApprovalState = 'pending' | 'decided'
export type Policy = components['schemas']['PolicyOut']
export type PolicyVersion = components['schemas']['PolicyVersionOut']
export type Correction = components['schemas']['CorrectionOut']
export type CorrectionIn = components['schemas']['CorrectionIn']
export type WeeklyReview = components['schemas']['ReviewOut']
export type Department = components['schemas']['DepartmentOut']
export type DepartmentIn = components['schemas']['DepartmentIn']
export type SkillEntry = components['schemas']['SkillOut']
export type SystemHealth = components['schemas']['SystemHealth']
export type FinalReport = components['schemas']['Report']
export type AutonomyOut = components['schemas']['AutonomyOut']
export type AutonomyLevel = components['schemas']['AutonomyOut']['level']
export type Budgets = components['schemas']['Budgets']
export type BudgetsOut = components['schemas']['BudgetsOut']
export type PromptSummary = components['schemas']['PromptSummary']
export type PromptDetail = components['schemas']['PromptDetail']
export type PromptVersion = components['schemas']['PromptVersionOut']
export type ActivityItem = components['schemas']['ActivityItem']
export type ActivityPage = components['schemas']['ActivityPage']
export type BuildRun = components['schemas']['BuildRunOut']
export type RunTimeline = components['schemas']['RunOut']
export type RunSegment = components['schemas']['SegmentOut']
export type Repo = components['schemas']['RepoOut']
export type RepoIn = components['schemas']['RepoIn']
export type DeployStatus = components['schemas']['DeployStatus']
export type RepoResult = components['schemas']['RepoResultOut']
export type ActivityFilter ={ role?: string; task?: string; kind?: string; severity?: string }
export type Deliberation = components['schemas']['DeliberationOut']
export type PlanBody = components['schemas']['PlanBody']
export type CosEffectiveness = components['schemas']['EffectivenessOut']
export type ContextUsage = components['schemas']['ContextOut']
export type PointRating = 'up' | 'down'

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

/** FastAPI sends a string for our own refusals and a list of {loc, msg} for a body that failed validation. */
export function detailText(detail: unknown): string | undefined {
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    const parts = detail.map((d: { loc?: unknown[]; msg?: string }) => {
      const field = (d.loc ?? []).filter((p) => p !== 'body').join(' ')
      return field ? `${field}: ${d.msg ?? 'invalid'}` : (d.msg ?? 'invalid')
    })
    return parts.join('; ')
  }
  return undefined
}

let csrf = ''
export const setCsrf = (t: string) => {
  csrf = t
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const method = init.method ?? 'GET'
  const headers: Record<string, string> = { 'Content-Type': 'application/json' }
  if (method !== 'GET') headers['X-CSRF-Token'] = csrf
  const res = await fetch(path, { ...init, headers: { ...headers, ...(init.headers as Record<string, string>) }, credentials: 'same-origin' })
  if (!res.ok) {
    let detail = res.statusText
    try {
      detail = detailText(((await res.json()) as { detail?: unknown }).detail) ?? detail
    } catch {
      /* non-JSON error body */
    }
    throw new ApiError(res.status, detail)
  }
  return res.status === 204 ? (undefined as T) : ((await res.json()) as T)
}

export const api = {
  me: () => request<Session>('/api/auth/me'),
  login: (email: string, password: string) =>
    request<Session>('/api/auth/login', {
      method: 'POST',
      headers: { 'X-Requested-With': 'aiorg' },
      body: JSON.stringify({ email, password }),
    }),
  logout: () => request<void>('/api/auth/logout', { method: 'POST' }),
  roles: () => request<Role[]>('/api/roles'),
  rolesActivity: () => request<RoleActivity[]>('/api/roles/activity'),
  thread: (a: string, b: string) =>
    request<ThreadMessage[]>(`/api/messages/thread?a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}&limit=${THREAD_LIMIT + 1}`),
  tasks: () => request<Task[]>('/api/tasks'),
  task: (id: string) => request<TaskDetail>(`/api/tasks/${encodeURIComponent(id)}`),
  createTask: (title: string, description: string, repoId: string | null = null) =>
    request<Task>('/api/tasks', {
      method: 'POST',
      body: JSON.stringify({ title, description, assignee: 'ceo', repo_id: repoId }),
    }),
  repos: () => request<Repo[]>('/api/repos'),
  createRepo: (r: RepoIn) => request<Repo>('/api/repos', { method: 'POST', body: JSON.stringify(r) }),
  updateRepo: (id: string, r: RepoIn) =>
    request<Repo>(`/api/repos/${encodeURIComponent(id)}`, { method: 'PUT', body: JSON.stringify(r) }),
  transition: (id: string, to: string) =>
    request<Task>(`/api/tasks/${encodeURIComponent(id)}/transition`, { method: 'POST', body: JSON.stringify({ to }) }),
  events: () => request<OrgEvent[]>('/api/events?limit=30'),
  activity: (f: ActivityFilter, before?: number) => {
    const q = new URLSearchParams({ limit: '50' })
    for (const [k, v] of Object.entries(f)) if (v) q.set(k, v)
    if (before) q.set('before', String(before))
    return request<ActivityPage>(`/api/activity?${q.toString()}`)
  },
  buildRuns: () => request<BuildRun[]>('/api/activity/builds'),
  usage: () => request<UsageOut>('/api/usage'),
  cosEffectiveness: () => request<CosEffectiveness>('/api/usage/cos'),
  contextUsage: () => request<ContextUsage>('/api/usage/context'),
  deliberation: (taskId: string) => request<Deliberation | null>(`/api/tasks/${encodeURIComponent(taskId)}/deliberation`),
  ratePoint: (id: string, round: number, point: number, rating: PointRating | null) =>
    request<Deliberation>(`/api/deliberations/${encodeURIComponent(id)}/rating`, {
      method: 'POST',
      body: JSON.stringify({ round, point, rating }),
    }),
  adminStatus: () => request<AdminStatus>('/api/admin/status'),
  stop: (reason: string) => request<AdminStatus>('/api/admin/stop', { method: 'POST', body: JSON.stringify({ reason }) }),
  resume: () => request<AdminStatus>('/api/admin/resume', { method: 'POST' }),
  deadLetter: () => request<DeadLetter[]>('/api/admin/dead-letter'),
  retryDeadLetter: (id: string) =>
    request<void>(`/api/admin/dead-letter/${encodeURIComponent(id)}/retry`, { method: 'POST' }),
  role: (slug: string) => request<RoleDetail>(`/api/roles/${encodeURIComponent(slug)}`),
  workspace: (slug: string) => request<RoleWorkspace>(`/api/roles/${encodeURIComponent(slug)}/workspace`),
  constitution: () => request<Constitution>('/api/constitution'),
  saveConstitution: (text: string) =>
    request<Constitution>('/api/constitution', { method: 'PUT', body: JSON.stringify({ text }) }),
  constitutionVersions: () => request<ConstitutionVersion[]>('/api/constitution/versions'),
  constitutionVersion: (v: number) => request<Constitution>(`/api/constitution/versions/${v}`),
  notifySettings: () => request<NotifySettings>('/api/settings/notify'),
  saveNotifySettings: (s: NotifySettings) =>
    request<NotifySettings>('/api/settings/notify', { method: 'PUT', body: JSON.stringify(s) }),
  autonomy: () => request<AutonomyOut>('/api/settings/autonomy'),
  saveAutonomy: (level: AutonomyLevel, autoDeploy: boolean) =>
    request<AutonomyOut>('/api/settings/autonomy', {
      method: 'PUT',
      body: JSON.stringify({ level, auto_deploy: autoDeploy }),
    }),
  budgets: () => request<BudgetsOut>('/api/settings/budgets'),
  saveBudgets: (b: Budgets) => request<BudgetsOut>('/api/settings/budgets', { method: 'PUT', body: JSON.stringify(b) }),
  prompts: () => request<PromptSummary[]>('/api/prompts'),
  prompt: (key: string) => request<PromptDetail>(`/api/prompts/${encodeURIComponent(key)}`),
  promptVersion: (key: string, v: number) =>
    request<PromptVersion>(`/api/prompts/${encodeURIComponent(key)}/versions/${v}`),
  savePrompt: (key: string, text: string) =>
    request<PromptVersion>(`/api/prompts/${encodeURIComponent(key)}`, { method: 'PUT', body: JSON.stringify({ text }) }),
  resetPrompt: (key: string) => request<PromptVersion>(`/api/prompts/${encodeURIComponent(key)}/reset`, { method: 'POST' }),
  chat: () => request<ChatMessage[]>('/api/chat'),
  postChat: (text: string, about?: string) =>
    request<ChatPosted>('/api/chat', { method: 'POST', body: JSON.stringify({ text, about: about ?? null }) }),
  briefings: () => request<Briefing[]>('/api/briefings'),
  briefing: (id: string) => request<BriefingDetail>(`/api/briefings/${encodeURIComponent(id)}`),
  runBriefing: () => request<Briefing>('/api/briefings', { method: 'POST' }),
  alerts: () => request<AlertList>('/api/alerts'),
  markRead: (ids: string[]) =>
    request<void>('/api/alerts/read', { method: 'POST', body: JSON.stringify({ ids }) }),
  approvals: (state: ApprovalState) => request<Approval[]>(`/api/approvals?state=${state}`),
  decideApproval: (id: string, decision: 'approve' | 'reject', reason: string) =>
    request<Approval>(`/api/approvals/${encodeURIComponent(id)}/decision`, {
      method: 'POST',
      body: JSON.stringify({ decision, reason }),
    }),
  policies: () => request<Policy[]>('/api/policies'),
  revertPolicy: (key: string, version: number) =>
    request<Policy>(`/api/policies/${encodeURIComponent(key)}/revert`, { method: 'POST', body: JSON.stringify({ version }) }),
  corrections: () => request<Correction[]>('/api/corrections'),
  createCorrection: (c: CorrectionIn) => request<Correction>('/api/corrections', { method: 'POST', body: JSON.stringify(c) }),
  retryCorrection: (id: string) => request<Correction>(`/api/corrections/${encodeURIComponent(id)}/retry`, { method: 'POST' }),
  reviews: () => request<WeeklyReview[]>('/api/reviews'),
  runReview: () => request<WeeklyReview>('/api/reviews/run', { method: 'POST' }),
  departments: () => request<Department[]>('/api/departments'),
  proposeDepartment: (d: DepartmentIn) =>
    request<Department>('/api/departments', { method: 'POST', body: JSON.stringify(d) }),
  skills: () => request<SkillEntry[]>('/api/skills'),
  systemHealth: () => request<SystemHealth>('/api/system/health'),
  finalReport: () => request<FinalReport>('/api/system/report'),
  testAlert: () => request<AlertItem>('/api/alerts/test', { method: 'POST' }),
  evidence: (kind: string, id: string) =>
    request<Evidence>(`/api/evidence/${encodeURIComponent(kind)}/${encodeURIComponent(id)}`),
}

/** Where an evidence record is shown in the dashboard. */
export function evidenceHref(kind: string, id: string): string {
  if (kind === 'task') return `/tasks/${encodeURIComponent(id)}`
  if (kind === 'briefing') return `/briefings/${encodeURIComponent(id)}`
  return `/evidence/${encodeURIComponent(kind)}/${encodeURIComponent(id)}`
}
