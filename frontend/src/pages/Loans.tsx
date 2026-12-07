import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, type Catalog, type Loan, type Shift } from '../api'
import { useAuth } from '../auth'
import { ErrorBox, Loading, Modal, StatusBadge, useAsync, useToast } from '../components/common'
import { LoanStatusBadge, ModeBadge, coordText } from '../components/LoanBits'
import { formTimeToMin, fmtDuration, WEEKDAY_CN } from '../format'

const STATUS_FILTERS = [
  { key: '', label: '全部' },
  { key: 'approving', label: '三方审批中' },
  { key: 'effective', label: '生效/进行' },
  { key: 'completed', label: '已完成' },
  { key: 'cancelled', label: '已取消' },
  { key: 'rejected', label: '已拒绝' },
  { key: 'terminated', label: '异常终止' },
]

export default function LoansPage() {
  const { employee } = useAuth()
  const nav = useNavigate()
  const toast = useToast()
  const [status, setStatus] = useState('')
  const [showCreate, setShowCreate] = useState(false)
  const q = useAsync<{ loans: Loan[] }>(() => api('GET', `/loans${status ? `?status=${status}` : ''}`), [status])
  const catQ = useAsync<Catalog>(() => api('GET', '/catalog'), [])
  const weekQ = useAsync<{ shifts: Shift[] }>(() => api('GET', '/schedule/week?week=0'), [])

  const isEmployee = employee?.role === 'employee'
  const catalog = catQ.data
  const weekShifts = weekQ.data?.shifts ?? []

  const myShifts = useMemo(
    () => weekShifts.filter((s) => s.status === 'published'
      && (isEmployee ? s.assignee_id === employee?.id : true)),
    [weekShifts, isEmployee, employee?.id],
  )

  async function reload() { q.reload() }

  return (
    <div>
      <div className="page-head">
        <div>
          <h1>跨店借调审批</h1>
          <div className="sub">
            员工借去隔壁门店帮忙<b>不改变正式所属门店</b>、不发全店通用账号。
            三方齐备才生效：<b>原店主管</b>批准释放的已发布班次范围（可只同意一半时段）→
            <b>接收店主管</b>确认岗位/时段/负责人 → <b>员工本人</b>确认地点与往返说明。
            借调是原班内的责任分段，往返固定 {20} 分钟计入原班，工时不重复计。
          </div>
        </div>
        <div className="actions">
          <button className="btn btn-ghost" onClick={() => nav('/receive')}>🏪 接收店模拟任务系统</button>
          <button className="btn btn-primary" onClick={() => setShowCreate(true)}>＋ 发起跨店借调</button>
        </div>
      </div>

      <div className="alert alert-info">
        完整演练路径：发起后在详情页完成三方审批 → 「员工行程」记录到店签到/接班/工作结束/返回原店 →
        「邻店任务」用两种接入协议领取任务（含 50 人/10 到岗与断连 30 分钟对照剧本）→ 「返岗页」由原店主管确认恢复。
      </div>

      <div className="pill-filter mb-16">
        {STATUS_FILTERS.map((f) => (
          <button key={f.key} className={status === f.key ? 'active' : ''} onClick={() => setStatus(f.key)}>{f.label}</button>
        ))}
      </div>

      {q.loading && <Loading />}
      {q.error ? <ErrorBox error={q.error} onReload={q.reload} /> : null}
      {q.data && (
        <div className="grid" style={{ gap: 12 }}>
          {q.data.loans.length === 0 && <div className="card empty">暂无借调案，点击右上角「发起跨店借调」。</div>}
          {q.data.loans.map((l) => (
            <div key={l.id} className="card loan-list-card" onClick={() => nav(`/loans/${l.id}`)}>
              <div className="flex-between wrap">
                <div className="flex gap-8 wrap">
                  <b className="mono" style={{ fontSize: 15 }}>{l.code}</b>
                  <LoanStatusBadge loan={l} />
                  <ModeBadge loan={l} />
                  {l.batch_code && <span className="badge badge-violet">{l.batch_code}</span>}
                </div>
                <div className="flex gap-8">
                  <button className="btn btn-ghost btn-sm" onClick={(e) => { e.stopPropagation(); nav(`/itinerary/${l.id}`) }}>员工行程</button>
                  <button className="btn btn-soft btn-sm" onClick={(e) => { e.stopPropagation(); nav(`/return/${l.id}`) }}>返岗页</button>
                  <button className="btn btn-primary btn-sm" onClick={(e) => { e.stopPropagation(); nav(`/loans/${l.id}`) }}>审批详情 →</button>
                </div>
              </div>
              <div className="grid grid-4 mt-12">
                <Field label="借调员工（自然人）" value={`${l.person.name} · ${l.person.employee_no}`}
                  sub={`正式所属：${l.home_store.name}`} />
                <Field label="原班 / 释放窗" value={l.orig_shift ? `${l.orig_shift.code} · ${l.orig_shift.post_name}` : '—'}
                  sub={`释放 ${coordText(l.home_release_start_min ?? l.scope.rel_s)} → ${coordText(l.home_release_end_min ?? l.scope.rel_e)}`} />
                <Field label="接收店岗位时段" value={`${l.recv_store.name} · ${l.recv_post?.name ?? '—'}`}
                  sub={`${coordText(l.recv_start_min ?? l.want_recv_start_min)} → ${coordText(l.recv_end_min ?? l.want_recv_end_min)}（${fmtDuration((l.recv_end_min ?? l.want_recv_end_min) - (l.recv_start_min ?? l.want_recv_start_min))}）`} />
                <Field label="三方进度 / 接入"
                  value={`${l.approvals.filter((a) => ['approved', 'confirmed'].includes(a.decision)).length}/3 方就绪`}
                  sub={`档案 ${l.profiles.length} 份 · 交换 ${l.exchange_count} 次 · 任务 ${l.tasks.length}`} />
              </div>
              <div className="flex gap-8 wrap mt-12">
                {l.approvals.map((a) => (
                  <span key={a.party} className="small">
                    <StatusBadge
                      status={a.decision === 'pending' ? 'pending' : a.decision === 'rejected' ? 'rejected' : 'confirmed'}
                      label={`${a.party_label}·${a.decision === 'pending' ? '待办' : a.decision === 'rejected' ? '拒绝' : '就绪'}`}
                    />
                  </span>
                ))}
                <span className="small muted" style={{ marginLeft: 'auto' }}>创建 {l.created_text}</span>
              </div>
            </div>
          ))}
        </div>
      )}

      {showCreate && catalog && (
        <CreateLoanModal
          catalog={catalog}
          shifts={myShifts}
          isEmployee={isEmployee}
          myId={employee?.id ?? ''}
          onClose={() => setShowCreate(false)}
          onCreated={(id) => { setShowCreate(false); toast('借调申请已创建，请完成三方审批', 'success'); q.reload(); nav(`/loans/${id}`) }}
        />
      )}
    </div>
  )
}

function Field({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div>
      <div className="small muted-3">{label}</div>
      <div style={{ fontWeight: 650 }}>{value}</div>
      {sub && <div className="small muted">{sub}</div>}
    </div>
  )
}

function CreateLoanModal({ catalog, shifts, isEmployee, myId, onClose, onCreated }: {
  catalog: Catalog
  shifts: Shift[]
  isEmployee: boolean
  myId: string
  onClose: () => void
  onCreated: (id: string) => void
}) {
  const toast = useToast()
  const [personId, setPersonId] = useState(isEmployee ? myId : '')
  const [shiftId, setShiftId] = useState('')
  const [recvStore, setRecvStore] = useState('store-2')
  const [postId, setPostId] = useState('')
  const [day, setDay] = useState(0)
  const [startHM, setStartHM] = useState('11:00')
  const [endHM, setEndHM] = useState('13:00')
  const [mode, setMode] = useState<Loan['access_mode']>('local_profile')
  const [confirmed, setConfirmed] = useState(true)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<unknown>(null)

  const employeeOptions = catalog.employees.filter((e) => e.role === 'employee')
  const storePosts = catalog.posts.filter((p) => p.store_id === recvStore)
  const personShifts = shifts.filter((s) => s.assignee_id === personId)
  const selectedShift = shifts.find((s) => s.id === shiftId)

  const rs = formTimeToMin(day, startHM)
  const re = formTimeToMin(day, endHM)
  const hs = rs - 20
  const he = re + 20
  const windowOk = selectedShift ? hs >= selectedShift.start_min && he <= selectedShift.end_min : null

  async function submit() {
    setErr(null)
    if (!personId) { toast('请选择借调员工', 'error'); return }
    if (!shiftId) { toast('请选择原店已发布班次', 'error'); return }
    if (!postId) { toast('请选择接收店岗位', 'error'); return }
    if (re <= rs) { toast('接收时段结束必须晚于开始', 'error'); return }
    setBusy(true)
    try {
      const body: any = {
        orig_shift_id: shiftId, recv_store_id: recvStore, recv_post_id: postId,
        recv_start_min: rs, recv_end_min: re, access_mode: mode, employee_confirmed: confirmed,
      }
      if (!isEmployee) body.employee_id = personId
      const created = await api<Loan>('POST', '/loans', body)
      onCreated(created.id)
    } catch (e) {
      setErr(e)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal title="发起跨店借调（原班内责任分段）" onClose={onClose} wide
      footer={<>
        <button className="btn btn-ghost" onClick={onClose}>取消</button>
        <button className="btn btn-primary" disabled={busy} onClick={submit}>{busy ? '提交中…' : '提交借调申请'}</button>
      </>}>
      {err ? <ErrorBox error={err} /> : null}
      <div className="form-row-3">
        {!isEmployee && (
          <div className="field">
            <label>借调员工（正式所属门店不变）</label>
            <select className="input" value={personId} onChange={(e) => { setPersonId(e.target.value); setShiftId('') }}>
              <option value="">选择员工…</option>
              {employeeOptions.map((e) => <option key={e.id} value={e.id}>{e.employee_no} {e.name}</option>)}
            </select>
          </div>
        )}
        <div className="field" style={isEmployee ? { gridColumn: 'span 2' } : undefined}>
          <label>原店已发布班次（借调挂在该班内）</label>
          <select className="input" value={shiftId} onChange={(e) => setShiftId(e.target.value)}>
            <option value="">{personId ? '选择原班…' : '请先选择员工'}</option>
            {personShifts.map((s) => (
              <option key={s.id} value={s.id}>{s.code} · {s.range_text} · {s.post_name}（当前责任 {s.assignee_name}）</option>
            ))}
          </select>
        </div>
        <div className="field">
          <label>接收门店（隔壁店）</label>
          <select className="input" value={recvStore} onChange={(e) => { setRecvStore(e.target.value); setPostId('') }}>
            {catalog.stores.filter((s) => s.id !== 'store-1').map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </select>
        </div>
      </div>
      <div className="form-row-3">
        <div className="field">
          <label>接收店批准岗位（权限仅限该岗位时段）</label>
          <select className="input" value={postId} onChange={(e) => setPostId(e.target.value)}>
            <option value="">选择岗位…</option>
            {storePosts.map((p) => <option key={p.id} value={p.id}>{p.name}（{p.code}）</option>)}
          </select>
        </div>
        <div className="field">
          <label>接收在岗日期</label>
          <select className="input" value={day} onChange={(e) => setDay(Number(e.target.value))}>
            {WEEKDAY_CN.map((d, i) => <option key={d} value={i}>{d}（第{i}天）</option>)}
          </select>
        </div>
        <div className="form-row" style={{ gridTemplateColumns: '1fr 1fr', gap: 8 }}>
          <div className="field"><label>接班 HH:MM</label><input className="input" type="time" value={startHM} onChange={(e) => setStartHM(e.target.value)} /></div>
          <div className="field"><label>下班 HH:MM</label><input className="input" type="time" value={endHM} onChange={(e) => setEndHM(e.target.value)} /></div>
        </div>
      </div>

      <div className="alert alert-info" style={{ fontSize: 12.5 }}>
        固定旅途 <b>20 分钟/程</b> 计入原班：派生原店释放窗 = <b>{coordText(hs)} → {coordText(he)}</b>
        （去程 {startHM} 前 20 分出发，返程 {endHM} 后 20 分到原店）。
        {selectedShift && (
          windowOk
            ? <span style={{ color: 'var(--green)' }}> ✅ 释放窗完整落在原班 {selectedShift.code} 的 {coordText(selectedShift.start_min)}→{coordText(selectedShift.end_min)} 内。</span>
            : <span style={{ color: 'var(--red)' }}> ❌ 释放窗超出原班 {selectedShift.code}（{coordText(selectedShift.start_min)}→{coordText(selectedShift.end_min)}）：会出现“原班下班即到 20 分钟外接班”，请提前出发或缩短时段。</span>
        )}
      </div>

      <div className="field">
        <label>员工进入接收店系统的身份接入协议（两种都已完整实现，可在详情/邻店任务页对照演练）</label>
        <div className="grid grid-2" style={{ gap: 10 }}>
          <label className={`proto-option ${mode === 'local_profile' ? 'active' : ''}`}>
            <input type="radio" checked={mode === 'local_profile'} onChange={() => setMode('local_profile')} />
            <div><b>临时本地人员档案</b><div className="small muted">生效即建只含自然人号/公开名/岗位时段的受限档案；断连时 30 分钟资格期内可办；结束归并历史。获批 50 人会预建 50 份。</div></div>
          </label>
          <label className={`proto-option ${mode === 'token_exchange' ? 'active' : ''}`}>
            <input type="radio" checked={mode === 'token_exchange'} onChange={() => setMode('token_exchange')} />
            <div><b>原店核验·30 分钟限时权</b><div className="small muted">不预建档案；每次领新任务向原店核验换绑定任务的 30 分钟权；原店断开不能取新权。10 位到岗者仅 10 次交换。</div></div>
          </label>
        </div>
      </div>
      <label className="flex gap-8 small" style={{ cursor: 'pointer' }}>
        <input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />
        我已确认接收门店地点与往返说明（提交即完成员工方确认；若主管后续收窄时段，需按新范围重新确认）
      </label>
    </Modal>
  )
}
