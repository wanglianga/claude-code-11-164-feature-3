import { useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { api, type Catalog, type Loan } from '../api'
import { useAuth } from '../auth'
import { ErrorBox, Loading, StatusBadge, useAsync, useToast } from '../components/common'
import { ApprovalCards, ErrorDetailBox, LoanStatusBadge, ModeBadge, QualCard, SegmentRail, coordText } from '../components/LoanBits'
import { formTimeToMin, minToForm, WEEKDAY_CN } from '../format'

export default function LoanDetailPage() {
  const { id } = useParams()!
  const nav = useNavigate()
  const { employee } = useAuth()
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const [actionErr, setActionErr] = useState<unknown>(null)

  const q = useAsync<Loan>(() => api('GET', `/loans/${id}`), [id])
  const catQ = useAsync<Catalog>(() => api('GET', '/catalog'), [])

  async function run(fn: () => Promise<any>, ok?: string) {
    setBusy(true); setActionErr(null)
    try {
      const d = await fn()
      if (ok) toast(ok, 'success')
      q.reload()
      return d
    } catch (e) {
      setActionErr(e)
      toast((e as any)?.detail?.message ?? (e as Error).message ?? '操作失败', 'error')
      return null
    } finally {
      setBusy(false)
    }
  }

  if (q.loading) return <Loading />
  if (q.error || !q.data) return <ErrorBox error={q.error} onReload={q.reload} />
  const loan = q.data
  const me = employee
  const isPerson = me?.id === loan.person.id
  const isHomeSup = me?.role === 'supervisor' && me.home_store_id === loan.home_store.id
  const isRecvStaff = (me?.role === 'supervisor' || me?.role === 'lead') && me.home_store_id === loan.recv_store.id
  const isScheduler = me?.role === 'scheduler'
  const approving = loan.status === 'approving'
  const effective = loan.status === 'effective'

  return (
    <div>
      <div className="page-head">
        <div>
          <div className="flex gap-8 wrap">
            <button className="btn btn-ghost btn-sm" onClick={() => nav('/loans')}>← 借调列表</button>
            <h1 style={{ display: 'inline' }}>{loan.code} 借调审批详情</h1>
            <LoanStatusBadge loan={loan} />
            <ModeBadge loan={loan} />
          </div>
          <div className="sub mt-8">
            {loan.person.name}（{loan.person.employee_no}，正式所属 {loan.home_store.name}）
            {' '}借调至 {loan.recv_store.name} · {loan.recv_post?.name}
            {loan.orig_shift && <> · 挂在原班 <b className="mono">{loan.orig_shift.code}</b>（{loan.orig_shift.range_text}）内</>}
          </div>
        </div>
        <div className="actions">
          <button className="btn btn-ghost" onClick={() => nav(`/itinerary/${loan.id}`)}>🧭 员工行程</button>
          <button className="btn btn-ghost" onClick={() => nav(`/return/${loan.id}`)}>🏠 返岗页</button>
          <button className="btn btn-primary" onClick={() => nav('/receive')}>🏪 邻店任务系统</button>
        </div>
      </div>

      {actionErr ? <ErrorDetailBox error={actionErr} /> : null}
      {loan.plan_issues.length > 0 && (
        <div className="card mb-16">
          <div className="card-title"><h2>当前门禁问题（{loan.plan_issues.length}）</h2></div>
          {loan.plan_issues.map((i, idx) => (
            <div className="issue-row" key={idx}><span className="icode">[{i.code}]</span><span>{i.message}</span></div>
          ))}
        </div>
      )}

      <div className="card mb-16">
        <div className="card-title"><h2>三方审批（齐备才生效）</h2>
          <span className="hint">范围任一变化，员工方确认自动失效需重认</span>
        </div>
        <ApprovalCards loan={loan} />
        <div className="mt-16">
          {approving && (
            <ApprovalActions loan={loan}
              canEmployee={isPerson}
              canHome={isHomeSup}
              canRecv={isRecvStaff}
              catalog={catQ.data}
              busy={busy}
              run={run}
            />
          )}
          {!approving && (
            <div className="alert alert-info mb-0">
              该案已进入「{loan.status_label}」终态。后续行程与返岗请使用
              <button className="btn btn-xs btn-soft ml-8" onClick={() => nav(`/itinerary/${loan.id}`)}>员工行程</button>
              <button className="btn btn-xs btn-soft ml-8" onClick={() => nav(`/return/${loan.id}`)}>返岗页</button>
            </div>
          )}
          {approving && !isPerson && !isHomeSup && !isRecvStaff && !isScheduler && (
            <div className="alert alert-warn mb-0">
              当前账号 <b>{me?.name}（{me?.employee_no}）</b> 不是本案三方当事人/主管。
              员工确认请用 <b>{loan.person.employee_no} {loan.person.name}</b> 登录；
              原店批准请用 <b>S002 周砚</b>；接收店确认请用 <b>S004 陆鸣</b>（或 S005 江栎）。
            </div>
          )}
        </div>
      </div>

      <div className="grid grid-2" style={{ gap: 16 }}>
        <div className="card">
          <div className="card-title"><h2>时间分段与责任（整数分钟坐标）</h2>
            <span className="hint">旅途 {loan.travel_min_each} 分钟/程</span>
          </div>
          <SegmentRail loan={loan} />
          <div className="small muted mt-12">
            派生边界：出发 {coordText(loan.segments.depart_home_min)} · 到店 {coordText(loan.segments.arrive_recv_min)} ·
            离岗 {coordText(loan.segments.depart_recv_min)} · 回原店 {coordText(loan.segments.arrive_home_min)}
          </div>
        </div>
        <div style={{ display: 'grid', gap: 16, alignContent: 'start' }}>
          <QualCard loan={loan} />
          <div className="card" style={{ padding: 14 }}>
            <div className="card-title"><h3>接收店任务（{loan.tasks.length}）</h3>
              {(isRecvStaff || isScheduler) && effective && (
                <RegisterTaskButton loan={loan} busy={busy} run={run} />
              )}
            </div>
            {loan.tasks.length === 0
              ? <div className="small muted">尚未登记绑定任务；接收店主管可在此按批准时段登记，或到「邻店任务系统」创建。</div>
              : <div className="grid" style={{ gap: 8 }}>
                {loan.tasks.map((t) => (
                  <div key={t.id} className="flex-between wrap" style={{ border: '1px solid var(--line)', borderRadius: 10, padding: '8px 12px' }}>
                    <div>
                      <b className="mono small">{t.code}</b> · {t.title}
                      <div className="small muted">{t.post_name} · {coordText(t.start_min)}→{coordText(t.end_min)} · {LOAN_TASK_STATUS[t.status] ?? t.status}</div>
                    </div>
                    <button className="btn btn-ghost btn-sm" onClick={() => nav('/receive')}>去操作</button>
                  </div>
                ))}
              </div>}
          </div>
        </div>
      </div>

      <div className="card mt-16">
        <div className="card-title"><h2>办理时间线（审计链）</h2></div>
        <div className="timeline">
          {loan.timeline.length === 0 && <div className="small muted">暂无事件</div>}
          {loan.timeline.map((e) => (
            <div key={e.id} className="tl-item">
              <div className="tl-time">{e.clock_text} · 坐标 {e.clock_min} · {e.actor_name || '系统'}</div>
              <div className="tl-msg"><span className="tl-type">{e.type}</span>{e.message}</div>
            </div>
          ))}
        </div>
      </div>

      {/* 异常操作：取消 / 终止 / 撤资格 */}
      <div className="card mt-16">
        <div className="card-title"><h2>异常与管控</h2></div>
        <div className="flex gap-8 wrap">
          {(isPerson || isHomeSup || isRecvStaff || isScheduler) && loan.status !== 'completed' && loan.status !== 'rejected' && (
            <ReasonButton label="取消借调（审批中/途中）" tone="btn-red" placeholder="取消原因，如：途中突发情况"
              busy={busy} onSubmit={(reason) => run(() => api('POST', `/loans/${loan.id}/cancel`, { reason }), '借调已取消，接收能力已收回')} />
          )}
          {effective && (isHomeSup || isRecvStaff || isScheduler) && (
            <ReasonButton label="异常终止（资格/超期）" tone="btn-red" placeholder="终止原因"
              busy={busy} onSubmit={(reason) => run(() => api('POST', `/loans/${loan.id}/terminate`, { reason }), '借调已终止，剩余任务停止')} />
          )}
          {effective && (isHomeSup || isScheduler) && (
            <ReasonButton label="模拟源资格被撤（即时同步）" tone="btn-amber" placeholder="撤销说明"
              busy={busy} onSubmit={(reason) => run(() => api('POST', `/loans/${loan.id}/source-revoke`, { reason }), '源资格撤销已即时同步，新任务全部拦截')} />
          )}
          {isPerson && effective && (
            <ReasonButton label="联系主管（保留当前去向）" tone="btn-ghost" placeholder="遇到的问题"
              busy={busy} onSubmit={(reason) => run(() => api('POST', `/loans/${loan.id}/escalate`, { reason }), '已记录并通知主管')} />
          )}
        </div>
      </div>
    </div>
  )
}

const LOAN_TASK_STATUS: Record<string, string> = {
  open: '待领取', claimed: '已领取', running: '进行中', done: '已完成', stopped: '已停止',
}

function ApprovalActions({ loan, canEmployee, canHome, canRecv, catalog, busy, run }: {
  loan: Loan
  canEmployee: boolean
  canHome: boolean
  canRecv: boolean
  catalog?: Catalog | null
  busy: boolean
  run: (fn: () => Promise<any>, ok?: string) => Promise<any>
}) {
  const empAppr = loan.approvals.find((a) => a.party === 'employee')!
  const homeAppr = loan.approvals.find((a) => a.party === 'home_supervisor')!
  const recvAppr = loan.approvals.find((a) => a.party === 'recv_supervisor')!
  const [empNote, setEmpNote] = useState('')
  const [homeNote, setHomeNote] = useState('')
  const [homeHalf, setHomeHalf] = useState(false)
  const [homeReason, setHomeReason] = useState('')
  const [recvNote, setRecvNote] = useState('')
  const [recvReason, setRecvReason] = useState('')

  // 接收店确认表单默认值：原店已批释放窗时取扣除往返的可行窗，否则取申请时段
  const defaultRs = loan.home_release_start_min != null ? loan.home_release_start_min + loan.travel_min_each : (loan.recv_start_min ?? loan.want_recv_start_min)
  const defaultRe = loan.home_release_end_min != null ? loan.home_release_end_min - loan.travel_min_each : (loan.recv_end_min ?? loan.want_recv_end_min)
  const f0 = minToForm(defaultRs)
  const f1 = minToForm(defaultRe)
  const [recvDay, setRecvDay] = useState(f0.absDay)
  const [recvStart, setRecvStart] = useState(f0.hhmm)
  const [recvEnd, setRecvEnd] = useState(f1.hhmm)
  const [postId, setPostId] = useState(loan.recv_post?.id ?? '')
  const [ownerId, setOwnerId] = useState(loan.recv_owner?.id ?? 'emp-rlead')

  const recvPosts = catalog?.posts.filter((p) => p.store_id === loan.recv_store.id) ?? []
  const recvOwners = catalog?.employees.filter((e) => e.home_store_id === loan.recv_store.id && (e.role === 'supervisor' || e.role === 'lead')) ?? []

  const halfWindow = () => {
    const s = loan.scope.rel_s, e = loan.scope.rel_e
    return { start: s, end: s + Math.round((e - s) / 2) }
  }

  return (
    <div className="grid grid-3" style={{ gap: 12 }}>
      {/* 员工确认 */}
      <div className="approval-action-box">
        <h4>① 员工本人确认地点与往返</h4>
        <div className="small muted mb-8">确认 {loan.recv_store.name}（{loan.recv_store.address}）与固定往返 {loan.travel_min_each} 分钟/程。</div>
        {empAppr.decision === 'confirmed' && empAppr.fingerprint_matches_now ? (
          <div className="alert alert-success mb-0">✅ 已按当前范围确认（{empAppr.actor_name} · {empAppr.decided_text}）</div>
        ) : canEmployee ? (
          <>
            <textarea className="input" rows={2} placeholder="确认备注（可选）" value={empNote} onChange={(e) => setEmpNote(e.target.value)} />
            <button className="btn btn-primary mt-8" disabled={busy}
              onClick={() => run(() => api('POST', `/loans/${loan.id}/employee-confirm`, { note: empNote }), '员工已确认地点与往返说明')}>
              {busy ? '提交中…' : '✔ 我确认地点与往返安排'}
            </button>
          </>
        ) : (
          <div className="small muted">待 {loan.person.employee_no} {loan.person.name} 登录确认{empAppr.decision === 'confirmed' && !empAppr.fingerprint_matches_now ? '（范围变更后需重新确认）' : ''}。</div>
        )}
      </div>

      {/* 原店主管 */}
      <div className="approval-action-box">
        <h4>② 原店主管批准释放班次范围</h4>
        {homeAppr.decision === 'approved' ? (
          <div className="alert alert-success mb-0">✅ 已批准释放 {coordText(loan.home_release_start_min)} → {coordText(loan.home_release_end_min)}
            {homeAppr.scope?.narrowed ? '（收窄范围）' : ''}。</div>
        ) : canHome ? (
          <>
            <label className="flex gap-8 small mb-8"><input type="checkbox" checked={homeHalf} onChange={(e) => setHomeHalf(e.target.checked)} />
              只同意一半时段（把申请释放窗收窄为前半段 {coordText(loan.scope.rel_s)} → {coordText(halfWindow().end)}）</label>
            <input className="input mb-8" placeholder="批准备注（可选）" value={homeNote} onChange={(e) => setHomeNote(e.target.value)} />
            <div className="flex gap-8 wrap">
              <button className="btn btn-green" disabled={busy} onClick={() => {
                const w = homeHalf ? halfWindow() : {}
                run(() => api('POST', `/loans/${loan.id}/home-approve`, { ...w, note: homeNote }),
                  homeHalf ? '已按一半时段批准释放范围' : '原店主管已完整批准释放窗')
              }}>{busy ? '提交中…' : '✔ 批准释放范围'}</button>
              <ReasonInline placeholder="拒绝原因" value={homeReason} onChange={setHomeReason}
                onSubmit={(reason) => run(() => api('POST', `/loans/${loan.id}/home-reject`, { reason }), '原店主管已拒绝')}
                btnClass="btn-red" label="拒绝" busy={busy} />
            </div>
          </>
        ) : (
          <div className="small muted">待原店主管 S002 周砚（{loan.home_store.name}）批准。</div>
        )}
      </div>

      {/* 接收店主管 */}
      <div className="approval-action-box">
        <h4>③ 接收店主管确认岗位/时段/负责人</h4>
        {recvAppr.decision === 'confirmed' ? (
          <div className="alert alert-success mb-0">✅ 已确认 {loan.recv_post?.name} {coordText(loan.recv_start_min)}→{coordText(loan.recv_end_min)}，负责人 {loan.recv_owner?.name}。</div>
        ) : canRecv ? (
          <>
            <select className="input mb-8" value={postId} onChange={(e) => setPostId(e.target.value)}>
              {recvPosts.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </select>
            <div className="form-row" style={{ marginBottom: 8 }}>
              <select className="input" value={recvDay} onChange={(e) => setRecvDay(Number(e.target.value))}>
                {WEEKDAY_CN.map((d, i) => <option key={d} value={i}>{d}</option>)}
              </select>
              <input className="input" type="time" value={recvStart} onChange={(e) => setRecvStart(e.target.value)} />
            </div>
            <div className="form-row" style={{ marginBottom: 8 }}>
              <span />
              <input className="input" type="time" value={recvEnd} onChange={(e) => setRecvEnd(e.target.value)} />
            </div>
            <select className="input mb-8" value={ownerId} onChange={(e) => setOwnerId(e.target.value)}>
              {recvOwners.map((e) => <option key={e.id} value={e.id}>负责人：{e.name}（{e.employee_no}·{e.role === 'supervisor' ? '主管' : '现场负责人'}）</option>)}
            </select>
            <input className="input mb-8" placeholder="确认备注（可选）" value={recvNote} onChange={(e) => setRecvNote(e.target.value)} />
            <div className="flex gap-8 wrap">
              <button className="btn btn-green" disabled={busy} onClick={() => run(() => api('POST', `/loans/${loan.id}/recv-confirm`, {
                post_id: postId, recv_start_min: formTimeToMin(recvDay, recvStart),
                recv_end_min: formTimeToMin(recvDay, recvEnd), owner_id: ownerId, note: recvNote,
              }), '接收店已确认岗位时段与负责人；三方齐备即生效')}>{busy ? '提交中…' : '✔ 确认接收安排'}</button>
              <ReasonInline placeholder="拒绝原因" value={recvReason} onChange={setRecvReason}
                onSubmit={(reason) => run(() => api('POST', `/loans/${loan.id}/recv-reject`, { reason }), '接收店已拒绝')}
                btnClass="btn-red" label="拒绝" busy={busy} />
            </div>
          </>
        ) : (
          <div className="small muted">待接收店主管 S004 陆鸣 / 现场负责人 S005 江栎确认。</div>
        )}
      </div>
    </div>
  )
}

function RegisterTaskButton({ loan, busy, run }: { loan: Loan; busy: boolean; run: (fn: () => Promise<any>, ok?: string) => Promise<any> }) {
  return (
    <button className="btn btn-soft btn-xs" disabled={busy}
      onClick={() => run(() => api('POST', '/loan-tasks', {
        store_id: loan.recv_store.id, post_id: loan.recv_post?.id, loan_id: loan.id,
        title: `${loan.person.name}·${loan.recv_post?.name}（借调 ${loan.code}）`,
        start_min: loan.recv_start_min ?? loan.want_recv_start_min,
        end_min: loan.recv_end_min ?? loan.want_recv_end_min,
        owner_id: loan.recv_owner?.id ?? 'emp-rlead',
      }), '已按批准时段登记绑定任务')}>＋ 登记本岗任务</button>
  )
}

function ReasonButton({ label, tone, placeholder, busy, onSubmit }: {
  label: string; tone: string; placeholder: string; busy: boolean; onSubmit: (reason: string) => void
}) {
  const [open, setOpen] = useState(false)
  const [reason, setReason] = useState('')
  if (!open) return <button className={`btn ${tone} btn-sm`} disabled={busy} onClick={() => setOpen(true)}>{label}</button>
  return (
    <span className="flex gap-8 wrap" style={{ flex: 1, minWidth: 280 }}>
      <input className="input" style={{ flex: 1, minWidth: 180 }} placeholder={placeholder} value={reason} onChange={(e) => setReason(e.target.value)} />
      <button className={`btn ${tone} btn-sm`} disabled={busy} onClick={() => { onSubmit(reason); setOpen(false); setReason('') }}>确认</button>
      <button className="btn btn-ghost btn-sm" onClick={() => setOpen(false)}>取消</button>
    </span>
  )
}

function ReasonInline({ placeholder, value, onChange, onSubmit, btnClass, label, busy }: {
  placeholder: string; value: string; onChange: (v: string) => void; onSubmit: (reason: string) => void
  btnClass: string; label: string; busy: boolean
}) {
  return (
    <span className="flex gap-8" style={{ flex: 1, minWidth: 220 }}>
      <input className="input" style={{ flex: 1 }} placeholder={placeholder} value={value} onChange={(e) => onChange(e.target.value)} />
      <button className={`btn ${btnClass} btn-sm`} disabled={busy} onClick={() => onSubmit(value)}>{label}</button>
    </span>
  )
}
