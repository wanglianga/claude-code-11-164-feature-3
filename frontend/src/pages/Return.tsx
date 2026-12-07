import { useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { api, LOAN_RESUME_LABEL, type Loan, type Shift } from '../api'
import { useAuth } from '../auth'
import { ErrorBox, Loading, useAsync, useToast } from '../components/common'
import { ErrorDetailBox, LoanStatusBadge, coordText } from '../components/LoanBits'

export default function ReturnPage() {
  const { id } = useParams()!
  const nav = useNavigate()
  const { employee } = useAuth()
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<unknown>(null)
  const [newShiftId, setNewShiftId] = useState('')
  const q = useAsync<Loan>(() => api('GET', `/loans/${id}`), [id])
  const weekQ = useAsync<{ shifts: Shift[] }>(() => api('GET', '/schedule/week?week=0'), [])

  async function call(action: () => Promise<any>, ok: string) {
    setBusy(true); setErr(null)
    try {
      await action()
      toast(ok, 'success')
      q.reload()
    } catch (e) {
      setErr(e)
      toast((e as any)?.detail?.message ?? (e as Error).message, 'error')
    } finally {
      setBusy(false)
    }
  }

  if (q.loading) return <Loading />
  if (q.error || !q.data) return <ErrorBox error={q.error} onReload={q.reload} />
  const loan = q.data
  const me = employee
  const iAmPerson = me?.id === loan.person.id
  const iAmHomeSup = me?.role === 'supervisor' && me.home_store_id === loan.home_store.id
  const returned = loan.journey.returned_home_min != null
  const completed = loan.status === 'completed'
  const origOwnerId = loan.orig_shift?.assignee_id ?? null
  const origOwnerName = loan.orig_shift?.assignee_name ?? '—'
  const stillMine = origOwnerId === loan.person.id
  const myPublishedShifts = (weekQ.data?.shifts ?? []).filter(
    (s) => s.status === 'published' && s.assignee_id === loan.person.id)

  return (
    <div style={{ maxWidth: 980, margin: '0 auto' }}>
      <div className="page-head">
        <div>
          <div className="flex gap-8 wrap">
            <button className="btn btn-ghost btn-sm" onClick={() => nav(`/loans/${loan.id}`)}>← 审批详情</button>
            <h1 style={{ display: 'inline' }}>返岗确认 · {loan.code}</h1>
            <LoanStatusBadge loan={loan} />
          </div>
          <div className="sub mt-8">
            员工点「已回」只记录返回原店的行程事实，<b>不会自动占回任何班次</b>；原岗位是否恢复必须由
            <b>原店主管</b>按当前责任快照确认。借调结束即收回接收店后续能力、停止剩余任务、归并临时档案历史。
          </div>
        </div>
        <div className="actions">
          <button className="btn btn-ghost" onClick={() => nav(`/itinerary/${loan.id}`)}>🧭 员工行程</button>
          <button className="btn btn-primary" onClick={() => nav('/loans')}>返回借调列表</button>
        </div>
      </div>

      {err ? <ErrorDetailBox error={err} /> : null}

      {/* 第 1 步：员工记录返回 */}
      <div className="card mb-16">
        <div className="card-title"><h2>第一步 · 员工记录返回原店</h2>
          <span className={`badge ${returned ? 'badge-green' : 'badge-amber'}`}>{returned ? `已于 ${loan.journey.returned_text}` : '尚未记录'}</span>
        </div>
        <div className="kv">
          <dt>计划返回坐标</dt><dd>{coordText(loan.segments.arrive_home_min)}（接收段结束 {coordText(loan.segments.work_end_min)} + 返程 {loan.travel_min_each} 分钟）</dd>
          <dt>实际返回记录</dt><dd>{loan.journey.returned_text ?? '—'}</dd>
          <dt>未完成任务</dt>
          <dd>{loan.tasks.filter((t) => ['open', 'claimed', 'running'].includes(t.status)).length} 个（有未结任务时不能记录返岗）</dd>
        </div>
        {!returned && loan.status === 'effective' && iAmPerson && (
          <button className="btn btn-primary mt-12" disabled={busy}
            onClick={() => call(() => api('POST', `/loans/${loan.id}/return-home`, { note: '返程完成，回到原店' }), '已记录返回原店，请原店主管确认原岗处置')}>
            {busy ? '提交中…' : '🏠 我已返回原店（仅记录行程）'}
          </button>
        )}
        {!returned && !iAmPerson && loan.status === 'effective' && (
          <div className="small muted mt-8">请以借调员工 <b>{loan.person.employee_no} {loan.person.name}</b> 登录后记录返回。</div>
        )}
      </div>

      {/* 第 2 步：原店主管确认 */}
      <div className="card mb-16">
        <div className="card-title"><h2>第二步 · 原店主管确认原岗处置</h2>
          <span className="hint">依据当前责任快照，不看员工是否点了“已回”</span>
        </div>

        <div className={`alert ${stillMine ? 'alert-success' : 'alert-error'}`}>
          {stillMine ? (
            <>原班 <b className="mono">{loan.orig_shift?.code}</b> 当前责任仍是 <b>{origOwnerName}（{loan.person.employee_no}）</b>：
            借调只是班内分段，正式责任从未转移，可确认原岗归位恢复。</>
          ) : (
            <>⚠️ 原班 <b className="mono">{loan.orig_shift?.code}</b> 当前责任人已是 <b>{origOwnerName}</b>，不是借调员工 {loan.person.name}——
            借调期间该班可能已通过换班/代班由他人承接。<b>员工点“已回”不能把班占回。</b></>
          )}
        </div>

        {completed ? (
          <div className="alert alert-success mb-0">
            ✅ 原店主管已完成返岗确认：<b>{LOAN_RESUME_LABEL[loan.resume_status] ?? loan.resume_status}</b>
            {loan.resume_shift_id && <>（新班坐标 {loan.resume_shift_id}）</>}；借调案于 {loan.finished_clock_min != null ? coordText(loan.finished_clock_min) : ''} 完结。
          </div>
        ) : returned && loan.status === 'effective' ? (
          iAmHomeSup ? (
            <div className="grid grid-2" style={{ gap: 12 }}>
              <button className="btn btn-green" disabled={busy}
                onClick={() => call(() => api('POST', `/loans/${loan.id}/home-return-confirm`, { resume: 'auto' }),
                  stillMine ? '已确认返岗，原班责任归位' : '已确认返岗：原班由当前承接人继续，不占回')}>
                {busy ? '提交中…' : stillMine ? '✔ 确认返岗 · 原岗恢复' : '✔ 确认返岗 · 原班归他人（不恢复）'}
              </button>
              {!stillMine && (
                <div>
                  <div className="field" style={{ marginBottom: 8 }}>
                    <label>或：为员工另行安排其当前承担的已发布原店班</label>
                    <select className="input" value={newShiftId} onChange={(e) => setNewShiftId(e.target.value)}>
                      <option value="">选择新班…</option>
                      {myPublishedShifts.map((s) => <option key={s.id} value={s.id}>{s.code} · {s.range_text} · {s.post_name}</option>)}
                    </select>
                  </div>
                  <button className="btn btn-amber" disabled={busy || !newShiftId}
                    onClick={() => call(() => api('POST', `/loans/${loan.id}/home-return-confirm`, { resume: 'new_shift', resume_shift_id: newShiftId }),
                      '已按新班安排确认返岗')}>
                    确认并改排新班
                  </button>
                </div>
              )}
            </div>
          ) : (
            <div className="alert alert-warn mb-0">
              请以原店主管 <b>S002 周砚</b>（{loan.home_store.name}）登录进行返岗确认；当前账号 {me?.name}（{me?.employee_no}）无权操作。
            </div>
          )
        ) : (
          <div className="small muted">等待员工完成第一步「记录返回原店」后，原店主管才能确认。</div>
        )}
      </div>

      {/* 收尾结果 */}
      <div className="grid grid-2" style={{ gap: 16 }}>
        <div className="card">
          <div className="card-title"><h2>收权与历史归并</h2></div>
          <div className="kv">
            <dt>接收店后续能力</dt><dd>{completed || loan.status === 'cancelled' || loan.status === 'terminated' ? '已收回' : '生效中（仅限批准岗位时段）'}</dd>
            <dt>剩余任务</dt><dd>{loan.tasks.filter((t) => ['open', 'claimed', 'running'].includes(t.status)).length} 个未结；结束/终止时自动停止</dd>
            <dt>临时档案</dt><dd>{loan.profiles.map((p) => `${p.id.slice(0, 10)}…=${p.status}`).join('；') || '无（token 路线）'}</dd>
            <dt>限时令牌</dt><dd>{loan.tokens.length === 0 ? '无' : loan.tokens.map((t) => `${t.status}#${t.exchange_seq}`).join('、')}；结束后重放一律 409</dd>
            <dt>历史归属</dt><dd>全部任务台账归并到自然人 <b>{loan.person.name}（{loan.person.employee_no}）</b>，临时档案不新增员工、不重复计工时</dd>
          </div>
        </div>
        <div className="card">
          <div className="card-title"><h2>四段责任小结</h2></div>
          <div className="grid" style={{ gap: 6 }}>
            {[
              ['计划/审批', loan.status === 'approving' ? '三方审批中' : '三方齐备已生效'],
              ['旅途（去/回）', `各 ${loan.travel_min_each} 分钟，计入原班释放窗，不可排其他任务`],
              ['到店签到', loan.journey.arrived_text ?? '未记录'],
              ['现场接班/工作结束', loan.journey.on_site_text ?? '未记录', loan.journey.work_end_text ?? '未记录'],
              ['返回原店', loan.journey.returned_text ?? '未记录'],
              ['原岗处置', LOAN_RESUME_LABEL[loan.resume_status] || '待原店确认'],
            ].map((row, i) => (
              <div key={i} className="chain-step"><span className="dot" style={{ marginTop: 7, background: 'var(--brand)' }} />
                <div><b>{row[0]}：</b>{row[1]}{row[2] ? ` / ${row[2]}` : ''}</div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  )
}
