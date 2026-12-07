// 跨店借调四个页面共享的展示组件与小工具。
import type { Loan, LoanApproval } from '../api'
import { StatusBadge } from './common'
import { fmtHM, fmtMD, waitText } from '../format'

export function LoanStatusBadge({ loan }: { loan: Loan }) {
  return <StatusBadge status={loan.status} label={loan.status_label} />
}

export function ModeBadge({ loan }: { loan: Loan }) {
  return (
    <span className={`badge ${loan.access_mode === 'local_profile' ? 'badge-violet' : 'badge-teal'}`}>
      {loan.access_mode_label}
    </span>
  )
}

/** 坐标 -> “MM-DD HH:MM”（与后端 fmt 同锚点，UTC 取分量）。 */
export function coordText(t: number | null | undefined): string {
  if (t === null || t === undefined) return '—'
  return `${fmtMD(t)} ${fmtHM(t)}`
}

/** 借调分段轨道：计划分段 + 四段实际记录。 */
export function SegmentRail({ loan }: { loan: Loan }) {
  return (
    <div className="loan-rail">
      {loan.segment_timeline.map((seg, idx) => {
        const isMilestone = seg.kind === 'milestone'
        const actual = seg.at_min ?? null
        const done = actual !== null
        const tone = seg.kind === 'travel' ? 'travel' : seg.kind === 'home' ? 'home' : isMilestone ? 'mile' : 'work'
        return (
          <div key={seg.key} className={`loan-seg ${tone} ${done ? 'done' : ''}`}>
            <div className="loan-seg-axis">
              <span className={`loan-seg-dot ${done ? 'on' : ''}`}>{isMilestone ? (done ? '✓' : '○') : ''}</span>
              {idx < loan.segment_timeline.length - 1 && <span className="loan-seg-line" />}
            </div>
            <div className="loan-seg-body">
              <div className="loan-seg-label">{seg.label}</div>
              {isMilestone ? (
                <div className="loan-seg-time">
                  {done ? (
                    <span className="loan-actual">实际 {coordText(actual)}</span>
                  ) : (
                    <span className="muted">未记录 · 计划 {coordText(seg.plan_min)}</span>
                  )}
                </div>
              ) : (
                <div className="loan-seg-time mono">
                  {coordText(seg.start_min)} → {coordText(seg.end_min)}
                  {seg.kind === 'travel' && <span className="badge badge-amber ml-8">固定 {loan.travel_min_each} 分钟·不可排任务</span>}
                  {seg.kind === 'on_site' && <span className="badge badge-blue ml-8">批准岗位段</span>}
                  {seg.kind === 'home' && <span className="badge badge-gray ml-8">原店责任段·工时不重复</span>}
                </div>
              )}
            </div>
          </div>
        )
      })}
    </div>
  )
}

export function QualCard({ loan }: { loan: Loan }) {
  const q = loan.qualification
  const linkDown = loan.link.status === 'down'
  return (
    <div className="card" style={{ padding: 14 }}>
      <div className="card-title"><h3>资格证明新鲜度（统一 30 分钟）</h3>
        <span className={`badge ${q.source_revoked ? 'badge-red' : q.fresh ? 'badge-green' : 'badge-amber'}`}>
          {q.source_revoked ? '源资格已撤' : q.fresh ? `有效期内·剩 ${waitText(q.remaining_min)}` : '已过30分钟·需重新核查'}
        </span>
      </div>
      <div className="kv">
        <dt>最近核验</dt><dd>{q.verified_text ?? '—'}（坐标 {q.verified_min ?? '—'}）</dd>
        <dt>证明到期</dt><dd>{q.expires_text ?? '—'}（坐标 {q.expires_min ?? '—'}）</dd>
        <dt>原店身份端</dt>
        <dd>
          <span className={`badge ${linkDown ? 'badge-red' : 'badge-green'}`}>
            {linkDown ? `断开中${loan.link.planned_recover_min != null ? `·预计坐标 ${loan.link.planned_recover_min} 恢复` : ''}` : '在线'}
          </span>
          {loan.link.note && <span className="small muted ml-8">{loan.link.note}</span>}
        </dd>
        <dt>接入协议</dt><dd>{loan.access_mode_label}；累计交换 {loan.exchange_count} 次；临时档案 {loan.profiles.length} 份</dd>
      </div>
      {q.source_revoked && (
        <div className="alert alert-error mt-12 mb-0">源资格撤销已即时同步：两条路线都不得再领新任务，已发限时权全部吊销。</div>
      )}
      {!q.source_revoked && !q.fresh && linkDown && (
        <div className="alert alert-warn mt-12 mb-0">资格证明超过 30 分钟且原店断开、无法重新核查：两路协议均停止领取新任务；在办工作保留并联系主管。</div>
      )}
    </div>
  )
}

const DECISION_BADGE: Record<string, { status: string; label: string }> = {
  pending: { status: 'pending', label: '待确认' },
  approved: { status: 'approved', label: '已批准' },
  confirmed: { status: 'confirmed', label: '已确认' },
  rejected: { status: 'rejected', label: '已拒绝' },
}

export function ApprovalCards({ loan }: { loan: Loan }) {
  return (
    <div className="grid grid-3" style={{ gap: 12 }}>
      {loan.approvals.map((a: LoanApproval) => {
        const db = DECISION_BADGE[a.decision] ?? DECISION_BADGE.pending
        return (
          <div key={a.party} className={`approval-card approval-${a.decision}`}>
            <div className="flex-between">
              <b>{a.party_label}</b>
              <StatusBadge status={db.status} label={db.label} />
            </div>
            <div className="small muted mt-8">
              {a.actor_name ? `${a.actor_name} · ${a.decided_text ?? ''}` : '尚未表态'}
            </div>
            {a.note && <div className="small mt-8">“{a.note}”</div>}
            {a.party === 'home_supervisor' && a.scope?.release_start != null && (
              <div className="small mono mt-8">
                批准释放窗：{coordText(a.scope.release_start)} → {coordText(a.scope.release_end)}
                {a.scope.narrowed && <span className="badge badge-amber ml-8">已收窄·半时段</span>}
              </div>
            )}
            {a.party === 'recv_supervisor' && a.scope?.recv_start != null && (
              <div className="small mono mt-8">
                确认 {a.scope.post_name}：{coordText(a.scope.recv_start)} → {coordText(a.scope.recv_end)}
                {a.scope.owner_name ? ` · 负责人 ${a.scope.owner_name}` : ''}
              </div>
            )}
            {a.party === 'employee' && a.decision === 'confirmed' && (
              <div className="small mt-8">地点：{loan.recv_store.name}；往返各 {loan.travel_min_each} 分钟（固定）</div>
            )}
            {a.party === 'employee' && a.decision === 'confirmed' && !a.fingerprint_matches_now && (
              <div className="alert alert-warn mt-8 mb-0" style={{ padding: '6px 10px' }}>
                范围已调整，该确认基于旧范围，需按最新时段重新确认。
              </div>
            )}
          </div>
        )
      })}
    </div>
  )
}

export function ErrorDetailBox({ error }: { error: unknown }) {
  if (!error) return null
  const e: any = error
  const d = e?.detail ?? {}
  const code = d?.code ?? e?.code ?? 'ERROR'
  const msg = d?.message ?? e?.message ?? String(error)
  return (
    <div className="alert alert-error">
      <b>操作未成功（{e?.status ?? '网络'} · {code}）</b>：{msg}
      {Array.isArray(d?.issues) && d.issues.length > 0 && (
        <ul>{d.issues.map((i: any, idx: number) => <li key={idx}>[{i.code}] {i.message}</li>)}</ul>
      )}
      {d?.wait_minutes != null && <div className="mt-8">预计还需等待 <b>{d.wait_minutes}</b> 分钟（原店恢复坐标 {d.planned_recover_min}）。</div>}
    </div>
  )
}
