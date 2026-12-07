// 与后端 API 对应的轻量客户端与类型（字段以后端序列化为准）。

const TOKEN_KEY = 'xq_sched_token'
const EMP_KEY = 'xq_sched_employee'

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY)
}
export function setSession(token: string, employee: Employee) {
  localStorage.setItem(TOKEN_KEY, token)
  localStorage.setItem(EMP_KEY, JSON.stringify(employee))
}
export function clearSession() {
  localStorage.removeItem(TOKEN_KEY)
  localStorage.removeItem(EMP_KEY)
}
export function getStoredEmployee(): Employee | null {
  try {
    const raw = localStorage.getItem(EMP_KEY)
    return raw ? (JSON.parse(raw) as Employee) : null
  } catch {
    return null
  }
}

export class ApiError extends Error {
  status: number
  detail: any
  code: string
  constructor(status: number, detail: any) {
    const code = detail?.code ?? (typeof detail === 'string' ? detail : 'ERROR')
    super(detail?.message ?? `请求失败（${status}）`)
    this.status = status
    this.detail = detail
    this.code = code
  }
}

export async function api<T = any>(method: string, path: string, body?: any): Promise<T> {
  const token = getToken()
  const res = await fetch(`/api${path}`, {
    method,
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  })
  const text = await res.text()
  let data: any = null
  if (text) {
    try {
      data = JSON.parse(text)
    } catch {
      data = text
    }
  }
  if (!res.ok) {
    throw new ApiError(res.status, data?.detail ?? data)
  }
  return data as T
}

// ---------------------------------------------------------------- 类型

export type Role = 'scheduler' | 'supervisor' | 'lead' | 'employee'

export interface Employee {
  id: string
  employee_no: string
  name: string
  role: Role
  home_store_id?: string
  skills?: Skill[]
}

export interface Skill {
  id: string
  employee_id: string
  post_id: string
  valid_from_min: number
  valid_to_min: number | null
  valid_from_text: string
  valid_to_text: string
  note?: string
}

export interface Catalog {
  stores: { id: string; name: string; code: string; address: string; note: string }[]
  posts: { id: string; store_id: string; code: string; name: string }[]
  employees: Employee[]
  skills: Skill[]
  clock: Clock
}

export interface Clock {
  now_min: number
  now_text: string
  now_full: string
  week_index: number
  weekday: number
}

export interface CommitmentInfo {
  id: string
  status: 'confirmed' | 'invalidated'
  source: string
  confirmed_clock_min: number
  confirmed_text: string
  scope_matches: boolean
}

export interface Responsibility {
  shift_id: string
  store_name: string
  post_name: string
  assignee_id: string
  assignee_name: string
  start_min: number
  end_min: number
  range_text: string
  source: string
  source_ref?: string
  published_text: string
}

export interface Shift {
  id: string
  code: string
  store_id: string
  store_name: string
  post_id: string
  post_name: string
  assignee_id: string
  assignee_name: string
  assignee_no?: string
  start_min: number
  end_min: number
  start_text: string
  end_text: string
  range_text: string
  duration_min: number
  status: 'draft' | 'published'
  version: number
  commitment?: CommitmentInfo | null
  responsibility?: Responsibility | null
  issue_codes: string[]
  locked_by: { request_id: string; code: string; status: string }[]
}

export interface Issue {
  code: string
  severity: string
  message: string
  facts: Record<string, any>
}

export interface WeekPayload {
  week_index: number
  start_min: number
  end_min: number
  clock: Clock
  shifts: Shift[]
  issues: Issue[]
  issue_counts: Record<string, number>
  employee_minutes: Record<string, Record<string, number>>
}

export interface Consent {
  id: string
  employee_id: string
  employee_name: string
  employee_no?: string
  party_role: 'initiator' | 'counterparty'
  status: 'pending' | 'consented' | 'withdrawn' | 'stale'
  scope_hash: string
  note: string
  created_clock_min: number
  created_text: string
  decided_clock_min: number | null
  decided_text: string | null
}

export interface FrozenScope {
  employee_id: string
  employee_name: string
  role: string
  action: 'bear' | 'release'
  shift_id: string
  code: string
  post_name: string
  store_name: string
  start_min: number
  end_min: number
  range_text: string
  scope_hash: string
}

export interface TimelineEvent {
  id: string
  operation_id: string
  clock_min: number
  clock_text: string
  actor_id?: string
  actor_name: string
  type: string
  request_id?: string
  shift_id?: string
  message: string
  payload: any
}

export interface SwapRequest {
  id: string
  code: string
  kind: 'delegate' | 'swap'
  status: 'consulting' | 'approved' | 'rejected' | 'cancelled'
  title: string
  store_id: string
  requester: Employee
  replacement: Employee
  orig_shift: Shift | null
  reverse_shift: Shift | null
  frozen_scopes: FrozenScope[]
  consents: Consent[]
  lock_shift_ids: string[]
  lock_shifts: Shift[]
  current_responsibility: Responsibility[]
  timeline: TimelineEvent[]
  projected: {
    changes: Record<string, string>
    issues: Issue[]
    all_issues: Issue[]
    valid: boolean
    employee_minutes: Record<string, Record<string, number>>
  }
  scope_dirty: boolean
  created_clock_min: number
  created_text: string
  decided_clock_min: number | null
  decided_text: string | null
  now_min: number
  waiting_minutes: number | null
  operation_id: string | null
  reject_reason?: string | null
  approved_by?: string | null
}

export interface Handover {
  shift_id: string
  incoming_employee_id: string
  checked_in_clock_min: number | null
  checked_in_by: string | null
  lead_confirmed_clock_min: number | null
  confirmed_by: string | null
  status: 'checked_in' | 'completed'
}

export interface BoardEntry extends Shift {
  expected: Responsibility
  handover: Handover | null
  actual_employee: Employee | null
  site_status: 'awaiting' | 'checked_in' | 'completed'
  late_minutes: number | null
  on_duty: boolean
  ongoing_now: boolean
  checked_in_text?: string | null
  confirmed_text?: string | null
}

export interface Board {
  day_index: number
  day_start_min: number
  day_end_min: number
  day_text: string
  now: Clock
  entries: BoardEntry[]
}

export interface Dashboard {
  clock: Clock
  counts: Record<string, number>
  active_requests: SwapRequest[]
  on_duty: BoardEntry[]
  pending_handovers: BoardEntry[]
  issue_counts: Record<string, number>
}

export interface AuditEvent extends TimelineEvent {}

export const ROLE_LABEL: Record<Role, string> = {
  scheduler: '排班员',
  supervisor: '主管',
  lead: '现场负责人',
  employee: '员工',
}

export const CONSENT_LABEL: Record<string, string> = {
  pending: '待同意',
  consented: '已同意',
  withdrawn: '已撤回',
  stale: '范围变更·需重新同意',
}

export const REQUEST_STATUS_LABEL: Record<string, string> = {
  consulting: '征询中',
  approved: '已批准生效',
  rejected: '已拒绝',
  cancelled: '已关闭',
}

export const ISSUE_LABEL: Record<string, string> = {
  OVERLAP: '班次重叠',
  REST_TOO_SHORT: '休息不足10小时',
  WEEK_HOURS_EXCEEDED: '周工时超40小时',
  SKILL_MISSING: '缺岗位技能',
  SKILL_EXPIRED_MIDSHIFT: '技能班中到期',
  SKILL_NOT_YET_VALID: '技能未生效',
  BAD_INTERVAL: '时间区间非法',
}

// ============================================================ 跨店借调

export type LoanStatus = 'approving' | 'effective' | 'completed' | 'cancelled' | 'rejected' | 'terminated'
export type LoanMode = 'local_profile' | 'token_exchange'
export type LoanParty = 'home_supervisor' | 'recv_supervisor' | 'employee'

export interface LoanApproval {
  party: LoanParty
  party_label: string
  decision: 'pending' | 'approved' | 'confirmed' | 'rejected'
  actor_id: string | null
  actor_name: string | null
  decided_clock_min: number | null
  decided_text: string | null
  fingerprint: string
  fingerprint_matches_now: boolean
  note: string
  scope: Record<string, any>
}

export interface LoanSegmentPlan {
  depart_home_min: number
  arrive_recv_min: number
  work_end_min: number
  depart_recv_min: number
  arrive_home_min: number
}

export interface LoanSegmentTimeline {
  key: string
  label: string
  start_min?: number | null
  end_min?: number | null
  at_min?: number | null
  plan_min?: number | null
  kind: 'home' | 'travel' | 'milestone' | 'on_site'
  responsibility?: string
}

export interface LocalPerson {
  id: string
  natural_person_id?: string
  natural_person_no: string
  public_name: string
  status: 'active' | 'merged' | 'cancelled' | 'deactivated'
  created_clock_min?: number
  merged_clock_min?: number | null
}

export interface LoanTokenBrief {
  token: string
  task_id: string
  issued_clock_min: number
  expires_clock_min: number
  expires_text: string
  status: 'active' | 'used' | 'revoked' | 'expired'
  exchange_seq: number
}

export interface LoanTask {
  id: string
  code: string
  store_id: string
  store_name: string
  post_id: string
  post_name: string
  title: string
  start_min: number
  end_min: number
  start_text: string
  end_text: string
  range_text: string
  duration_min: number
  owner_id: string | null
  owner_name: string | null
  loan_id: string | null
  loan_code: string | null
  status: 'open' | 'claimed' | 'running' | 'done' | 'stopped'
  access_mode: LoanMode | ''
  natural_person_id: string | null
  natural_person_name: string | null
  local_person: { id: string; natural_person_no: string; public_name: string; status: string } | null
  claimed_clock_min: number | null
  started_clock_min: number | null
  finished_clock_min: number | null
  stopped_clock_min: number | null
  stop_reason: string
  created_clock_min: number
}

export interface Loan {
  id: string
  code: string
  batch_code: string
  status: LoanStatus
  status_label: string
  access_mode: LoanMode
  access_mode_label: string
  person: Employee
  home_store: { id: string; name: string; code: string; address: string }
  recv_store: { id: string; name: string; code: string; address: string }
  orig_shift: Shift | null
  recv_post: { id: string; store_id: string; code: string; name: string } | null
  recv_owner: Employee | null
  want_recv_start_min: number
  want_recv_end_min: number
  home_release_start_min: number | null
  home_release_end_min: number | null
  recv_start_min: number | null
  recv_end_min: number | null
  travel_min_each: number
  travel_note: string
  scope: { rel_s: number; rel_e: number; post_id: string; rs: number; re: number; travel: number; fp: string }
  segments: LoanSegmentPlan
  segment_timeline: LoanSegmentTimeline[]
  approvals: LoanApproval[]
  tasks: LoanTask[]
  profiles: LocalPerson[]
  tokens: LoanTokenBrief[]
  exchange_count: number
  ledger: Record<string, any>[]
  timeline: TimelineEvent[]
  link: SourceLink
  qualification: {
    verified_min: number | null
    verified_text: string | null
    expires_min: number | null
    expires_text: string | null
    fresh: boolean
    remaining_min: number | null
    source_revoked: boolean
    fresh_ttl_min: number
  }
  journey: {
    arrived_recv_min: number | null
    arrived_text: string | null
    on_site_min: number | null
    on_site_text: string | null
    work_end_min: number | null
    work_end_text: string | null
    returned_home_min: number | null
    returned_text: string | null
    escalated_min: number | null
    escalate_reason: string
  }
  resume_status: '' | 'resumed' | 'reassigned' | 'new_shift'
  resume_shift_id: string | null
  cancel_reason: string
  cancelled_min: number | null
  terminate_reason: string
  terminated_min: number | null
  created_clock_min: number
  created_text: string
  effective_clock_min: number | null
  effective_text: string | null
  finished_clock_min: number | null
  now_min: number
  plan_issues: Issue[]
  activation_blocked: Issue[]
  natural_summary: {
    person_id: string
    employee_no: string | null
    name: string | null
    home_shift_minutes_in_orig: number
    loan_segment_minutes: number
    note: string
  }
}

export interface SourceLink {
  id?: number
  status: 'up' | 'down'
  changed_clock_min: number
  planned_recover_min: number | null
  note: string
}

export interface ScalePerson {
  loan_id: string
  code: string
  person_id: string
  person_no: string
  person_name: string
  arrived: boolean
  task: { id: string; code: string; status: string } | null
  exchange_count: number
  profile: { id: string; status: string } | null
}

export interface ScaleStats {
  present: boolean
  batch_code?: string
  mode?: LoanMode
  mode_label?: string
  approved: number
  arrived: number
  profiles_created: number
  exchange_count: number
  tasks: Record<string, number>
  link: SourceLink
  now_min?: number
  t0_min: number
  qual_fresh_min: number
  qual_expires_min: number
  people?: ScalePerson[]
}

export const LOAN_STATUS_STYLE: Record<string, string> = {
  approving: 'badge-amber',
  effective: 'badge-blue',
  completed: 'badge-green',
  cancelled: 'badge-gray',
  rejected: 'badge-red',
  terminated: 'badge-red',
}

export const LOAN_RESUME_LABEL: Record<string, string> = {
  resumed: '原岗已恢复',
  reassigned: '原班已由他人承接·不占回',
  new_shift: '已另行安排原店班次',
}

export const LOAN_TASK_STATUS_LABEL: Record<string, string> = {
  open: '待领取',
  claimed: '已领取·待接班',
  running: '现场进行中',
  done: '已完成',
  stopped: '已停止',
}
