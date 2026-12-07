import { useState } from 'react'
import { api, LOAN_TASK_STATUS_LABEL, type LoanTask, type ScaleStats } from '../api'
import { useAuth } from '../auth'
import { ErrorBox, Loading, Modal, useAsync, useToast } from '../components/common'
import { ErrorDetailBox } from '../components/LoanBits'
import { formTimeToMin, WEEKDAY_CN } from '../format'
import type { Catalog } from '../api'

export default function ReceivePage() {
  const { employee, login } = useAuth()
  const toast = useToast()
  const [busyId, setBusyId] = useState('')
  const [err, setErr] = useState<unknown>(null)
  const [tokens, setTokens] = useState<Record<string, string>>({})
  const [tokenInfo, setTokenInfo] = useState<Record<string, string>>({})
  const [scaleMode, setScaleMode] = useState<'local_profile' | 'token_exchange'>('local_profile')
  const [scaleBusy, setScaleBusy] = useState(false)
  const [showCreate, setShowCreate] = useState(false)
  const [identityBusy, setIdentityBusy] = useState('')

  const tasksQ = useAsync<{ tasks: LoanTask[]; link: any; now_min: number }>(
    () => api('GET', '/loan-tasks?store_id=store-2'), [],
  )
  const statsQ = useAsync<ScaleStats>(() => api('GET', '/loan-scale/stats'), [])
  const catQ = useAsync<Catalog>(() => api('GET', '/catalog'), [])

  const me = employee
  const canManageLink = me?.role === 'scheduler' || me?.role === 'supervisor'
  const canManageTasks = me?.role === 'scheduler'
    || (me?.role === 'supervisor' || me?.role === 'lead')

  async function refreshAll() { tasksQ.reload(); statsQ.reload() }

  async function act(key: string, fn: () => Promise<any>, ok: string) {
    setBusyId(key); setErr(null)
    try {
      const d = await fn()
      toast(ok, 'success')
      await refreshAll()
      return d
    } catch (e) {
      setErr(e)
      toast((e as any)?.detail?.message ?? (e as Error).message ?? '操作失败', 'error')
      return null
    } finally {
      setBusyId('')
    }
  }

  async function setLink(status: 'up' | 'down') {
    const now = tasksQ.data?.now_min ?? 600
    await act('link', () => api('POST', '/loans/source-link', status === 'down'
      ? { status: 'down', planned_recover_min: now + 20, note: '页面演练：断开20分钟' }
      : { status: 'up', note: '页面演练：恢复' }),
      status === 'down' ? '原店身份端已断开（计划20分钟后恢复）' : '原店身份端已恢复')
  }

  async function loadScale() {
    setScaleBusy(true); setErr(null)
    try {
      await api('POST', '/loan-scale/scenario', { mode: scaleMode })
      toast(`已加载 ${scaleMode === 'local_profile' ? '临时档案' : '限时权'} 50人/10到岗剧本`, 'success')
      await refreshAll()
    } catch (e) { setErr(e); toast((e as any)?.detail?.message ?? '加载失败', 'error') }
    finally { setScaleBusy(false) }
  }

  async function switchIdentity(no: string) {
    setIdentityBusy(no)
    try {
      await login(no, 'demo1234')
      toast(`已切换为 ${no} 身份操作接收店任务`, 'success')
      await refreshAll()
    } catch (e) {
      toast((e as any)?.message ?? '切换身份失败', 'error')
    } finally { setIdentityBusy('') }
  }

  if (tasksQ.loading || statsQ.loading) return <Loading />
  if (tasksQ.error || !tasksQ.data) return <ErrorBox error={tasksQ.error} onReload={tasksQ.reload} />

  const tasks = tasksQ.data.tasks
  const link = tasksQ.data.link
  const stats = statsQ.data

  return (
    <div>
      <div className="page-head">
        <div>
          <h1>接收门店 · 本地任务系统模拟</h1>
          <div className="sub">
            这里是隔壁店「星桥邻里店」的本地任务系统：任务只属于接收店、只对应借调批准的岗位与时段，
            <b>借调批准不扩成所有店权限</b>。员工进入系统的身份接入支持两条已明确协议，均可完整走通借调；
            所有资格证明只保证 <b>30 分钟</b> 新鲜。
          </div>
        </div>
        <div className="actions">
          {canManageTasks && <button className="btn btn-ghost" onClick={() => setShowCreate(true)}>＋ 登记本地任务</button>}
          <button className="btn btn-primary" onClick={refreshAll}>刷新</button>
        </div>
      </div>

      {err ? <ErrorDetailBox error={err} /> : null}

      {/* 原店连接 + 身份切换 */}
      <div className="grid grid-2 mb-16" style={{ gap: 16 }}>
        <div className="card" style={{ padding: 16 }}>
          <div className="card-title"><h2>原店身份端连接模拟</h2>
            <span className={`badge ${link.status === 'down' ? 'badge-red' : 'badge-green'}`}>
              {link.status === 'down' ? '● 断开' : '● 在线'}
            </span>
          </div>
          <div className="small muted">
            断开期间：<b>临时档案路线</b>凭 30 分钟内资格证明仍可领任务；<b>限时权路线</b>无法向原店核验、不能取新权。
            超过 30 分钟无法重新核查时，两路都停止新任务；源资格被撤则即时同步。
          </div>
          {canManageLink ? (
            <div className="flex gap-8 wrap mt-12">
              <button className="btn btn-red btn-sm" disabled={busyId === 'link' || link.status === 'down'} onClick={() => setLink('down')}>断开 20 分钟</button>
              <button className="btn btn-green btn-sm" disabled={busyId === 'link' || link.status === 'up'} onClick={() => setLink('up')}>恢复连接</button>
              {link.planned_recover_min != null && <span className="small muted">计划恢复坐标 {link.planned_recover_min}（当前 {tasksQ.data.now_min}）</span>}
            </div>
          ) : (
            <div className="small muted mt-8">连接开关需 S001 排班员 / S002 或 S004 主管操作。</div>
          )}
        </div>

        <div className="card" style={{ padding: 16 }}>
          <div className="card-title"><h2>当前操作身份</h2>
            <span className="badge badge-blue">{me?.employee_no} · {me?.name}</span>
          </div>
          <div className="small muted">
            领取/交换任务要求当前登录人就是借调自然人（接收店负责人可代记录开始/完成/停止）。
            规模剧本的 10 位到岗者工号为 L001–L010，可一键切换身份走协议动作。
          </div>
          <div className="flex gap-8 wrap mt-12">
            <button className="btn btn-soft btn-sm" onClick={() => switchIdentity('S001')} disabled={identityBusy !== ''}>切回 S001 林知夏（控剧本/连接）</button>
            {stats?.present && stats.people?.filter((p) => p.arrived).slice(0, 10).map((p) => (
              <button key={p.person_no} className="btn btn-ghost btn-xs" disabled={identityBusy !== ''}
                onClick={() => switchIdentity(p.person_no)} title={`以到岗者 ${p.person_name} 登录`}>
                {identityBusy === p.person_no ? '切换中…' : `切换 ${p.person_no}`}
              </button>
            ))}
          </div>
        </div>
      </div>

      {/* 50/10 规模剧本 + 协议对照 */}
      <div className="card mb-16">
        <div className="card-title">
          <h2>规模对照剧本：获批 50 人 · 实际到店 10 人</h2>
          <div className="flex gap-8">
            <div className="pill-filter">
              <button className={scaleMode === 'local_profile' ? 'active' : ''} onClick={() => setScaleMode('local_profile')}>方案A 临时档案</button>
              <button className={scaleMode === 'token_exchange' ? 'active' : ''} onClick={() => setScaleMode('token_exchange')}>方案B 限时权交换</button>
            </div>
            <button className="btn btn-primary btn-sm" disabled={scaleBusy} onClick={loadScale}>{scaleBusy ? '加载中…' : '加载该协议剧本'}</button>
          </div>
        </div>
        {stats?.present ? (
          <>
            <div className="grid grid-6" style={{ gap: 10 }}>
              <Stat num={stats.approved} label="获批借调" tone="brand" />
              <Stat num={stats.arrived} label="实际到店" tone="green" />
              <Stat num={stats.profiles_created} label="预建档案份数" tone="violet" />
              <Stat num={stats.exchange_count} label="身份交换次数" tone="teal" />
              <Stat num={stats.tasks.open + stats.tasks.claimed + stats.tasks.running} label="未完成任务" tone="amber" />
              <Stat num={stats.tasks.done} label="已完成任务" tone="green" />
            </div>
            <div className="table-wrap mt-12">
              <table className="tbl">
                <thead><tr><th>对照项</th><th>方案A：临时本地人员档案</th><th>方案B：原店核验·30分钟限时权</th></tr></thead>
                <tbody>
                  <tr><td>获批 50 人时的预建量</td><td>借调生效即预建 <b>50 份</b>受限档案（仅自然人号/公开名/岗位时段/资格副本）</td><td><b>0 份</b>档案，不为从没到岗者建资料</td></tr>
                  <tr><td>实际到店 10 人</td><td>10 份档案直接可用，领任务 <b>0 次交换</b></td><td>每位到岗者每个新任务交换 1 次，合计 <b>10 次交换</b></td></tr>
                  <tr><td>第0分钟资格核验、第10分钟原店断连20分钟、第15分钟领新任务</td><td>证明在 30 分钟期内（至第30分）→ <b>可办</b>（降级标记 degraded）</td><td>每次新任务都要交换，断连 → <b>SOURCE_LINK_DOWN 拒绝</b>，提示等待至第30分钟恢复，实际等待 15 分钟</td></tr>
                  <tr><td>延断至第35分钟</td><td>证明第30分钟已过期且无法重核 → 第30分钟后 <b>也停止新任务</b></td><td>同样 <b>不能取新权</b>；两路都保留在办工作并联系主管</td></tr>
                  <tr><td>结束后</td><td>档案 merged/deactivated，历史归并同一自然人，旧档案重放 409</td><td>令牌 revoked，旧令牌重放 409；原店断开期间不能取新权</td></tr>
                  <tr><td>本次加载批次实测</td><td colSpan={2}>当前批次 {stats.batch_code}（{stats.mode_label}）：档案 {stats.profiles_created} 份 · 交换 {stats.exchange_count} 次 ·
                    任务 {JSON.stringify(stats.tasks)} · 连接 {stats.link.status}</td></tr>
                </tbody>
              </table>
            </div>
          </>
        ) : (
          <div className="empty">尚未加载规模剧本。选择协议后点击「加载该协议剧本」，将确定性构造 50 份获批借调与 10 个到店任务（坐标锚定周一 10:00 资格核验）。</div>
        )}
      </div>

      {/* 任务看板 */}
      <div className="card">
        <div className="card-title"><h2>接收店任务看板（{tasks.length}）</h2>
          <span className="hint">任务时段/岗位必须落在借调批准范围内</span>
        </div>
        <div className="grid" style={{ gap: 12 }}>
          {tasks.map((t) => (
            <TaskCard key={t.id} t={t} meId={me?.id ?? ''} role={me?.role ?? 'employee'}
              busy={busyId === t.id} token={tokens[t.id] ?? ''} tokenInfo={tokenInfo[t.id] ?? ''}
              onExchange={() => act(t.id, async () => {
                const ex = await api<any>('POST', `/loan-tasks/${t.id}/exchange`, { loan_id: t.loan_id })
                setTokens((m) => ({ ...m, [t.id]: ex.token }))
                setTokenInfo((m) => ({ ...m, [t.id]: `${ex.expires_text} 到期（第${ex.exchange_seq}次交换）` }))
                return ex
              }, `任务 ${t.code} 已换取30分钟限时权`)}
              onClaim={() => act(t.id, () => api('POST', `/loan-tasks/${t.id}/claim`, {
                loan_id: t.loan_id,
                mode: t.access_mode || undefined,
                access_token: t.access_mode === 'token_exchange' ? tokens[t.id] : undefined,
              }), `任务 ${t.code} 领取成功`)}
              onStart={() => act(t.id, () => api('POST', `/loan-tasks/${t.id}/start`, { loan_id: t.loan_id }), `任务 ${t.code} 现场接班`)}
              onComplete={() => act(t.id, () => api('POST', `/loan-tasks/${t.id}/complete`, { loan_id: t.loan_id }), `任务 ${t.code} 工作结束`)}
              onStop={() => act(t.id, () => api('POST', `/loan-tasks/${t.id}/stop`, { reason: '接收店主管停止任务' }), `任务 ${t.code} 已停止`)}
            />
          ))}
        </div>
      </div>

      {showCreate && catQ.data && (
        <CreateTaskModal catalog={catQ.data} onClose={() => setShowCreate(false)}
          onCreated={() => { setShowCreate(false); refreshAll(); toast('任务已登记', 'success') }} />
      )}
    </div>
  )
}

function Stat({ num, label, tone }: { num: number; label: string; tone: 'brand' | 'green' | 'amber' | 'red' | 'teal' | 'violet' }) {
  const cls = { brand: 'accent-brand', green: 'accent-green', amber: 'accent-amber', red: 'accent-red', teal: 'accent-teal', violet: 'accent-brand' }[tone]
  return <div className={`stat ${cls}`}><div className="num">{num}</div><div className="label">{label}</div></div>
}

function TaskCard({ t, meId, role, busy, token, tokenInfo, onExchange, onClaim, onStart, onComplete, onStop }: {
  t: LoanTask
  meId: string
  role: string
  busy: boolean
  token: string
  tokenInfo: string
  onExchange: () => void
  onClaim: () => void
  onStart: () => void
  onComplete: () => void
  onStop: () => void
}) {
  const canStop = role === 'scheduler' || role === 'supervisor' || role === 'lead'
  const statusCls = t.status === 'done' ? 'badge-green' : t.status === 'running' ? 'badge-blue'
    : t.status === 'claimed' ? 'badge-teal' : t.status === 'stopped' ? 'badge-gray' : 'badge-amber'
  return (
    <div className="req-card" style={{ marginBottom: 0 }}>
      <div className="flex-between wrap">
        <div className="flex gap-8 wrap">
          <b className="mono">{t.code}</b>
          <span className="badge badge-blue">{t.post_name}</span>
          <span className={`badge ${statusCls}`}>{LOAN_TASK_STATUS_LABEL[t.status] ?? t.status}</span>
          {t.access_mode && <span className={`badge ${t.access_mode === 'local_profile' ? 'badge-violet' : 'badge-teal'}`}>
            {t.access_mode === 'local_profile' ? '本地档案' : '限时权'}
          </span>}
          {t.loan_code && <span className="badge badge-gray">借调 {t.loan_code}</span>}
        </div>
        <span className="small muted mono">{t.range_text}</span>
      </div>
      <div className="small mt-8">
        <b>{t.title}</b> · 负责人 {t.owner_name ?? '—'}
        {t.natural_person_name && <> · 承接自然人 <b>{t.natural_person_name}</b></>}
        {t.local_person && <> · 本地档案 {t.local_person.public_name}（{t.local_person.natural_person_no}，{t.local_person.status}）</>}
      </div>
      {tokenInfo && <div className="small muted mt-8">🔑 本次会话已交换令牌：{tokenInfo}（令牌仅存于本页面状态，刷新后需重新交换）</div>}
      {t.stop_reason && <div className="small muted mt-8">停止原因：{t.stop_reason}</div>}
      <div className="flex gap-8 wrap mt-12">
        {t.status === 'open' && t.loan_id && t.access_mode === 'token_exchange' && (
          <>
            <button className="btn btn-teal btn-sm" disabled={busy} onClick={onExchange}>{busy ? '处理中…' : '① 向原店核验·交换30分钟权'}</button>
            <button className="btn btn-primary btn-sm" disabled={busy || !token} onClick={onClaim}>② 凭限时权领取任务</button>
            {!token && <span className="small muted">需先交换（原店断开时交换会被拒绝并提示等待）</span>}
          </>
        )}
        {t.status === 'open' && t.loan_id && t.access_mode === 'local_profile' && (
          <button className="btn btn-primary btn-sm" disabled={busy} onClick={onClaim}>{busy ? '处理中…' : '✔ 以本地人员档案领取'}</button>
        )}
        {t.status === 'open' && !t.loan_id && (
          <span className="small muted">任务池模板未绑定借调案；请从借调详情「登记本岗任务」或加载规模剧本。</span>
        )}
        {t.status === 'claimed' && <button className="btn btn-green btn-sm" disabled={busy} onClick={onStart}>▶ 现场接班（记录 on_site）</button>}
        {t.status === 'running' && <button className="btn btn-green btn-sm" disabled={busy} onClick={onComplete}>⏹ 工作结束（写工时台账）</button>}
        {(t.status === 'open' || t.status === 'claimed' || t.status === 'running') && canStop && (
          <button className="btn btn-red btn-sm" disabled={busy} onClick={onStop}>停止任务</button>
        )}
        {t.status === 'done' && <span className="badge badge-green">任务已完成并归并自然人历史</span>}
        {t.status === 'stopped' && <span className="badge badge-gray">任务已停止，后续能力收回</span>}
        <span className="small muted" style={{ marginLeft: 'auto' }}>操作身份 {meId.slice(0, 12)}…</span>
      </div>
    </div>
  )
}

function CreateTaskModal({ catalog, onClose, onCreated }: { catalog: Catalog; onClose: () => void; onCreated: () => void }) {
  const toast = useToast()
  const [postId, setPostId] = useState('post2-cash')
  const [title, setTitle] = useState('')
  const [day, setDay] = useState(0)
  const [s, setS] = useState('11:00')
  const [e, setE] = useState('12:00')
  const [busy, setBusy] = useState(false)
  async function submit() {
    setBusy(true)
    try {
      await api('POST', '/loan-tasks', {
        store_id: 'store-2', post_id: postId, title: title || '接收店本地任务',
        start_min: formTimeToMin(day, s), end_min: formTimeToMin(day, e),
      })
      onCreated()
    } catch (err: any) {
      toast(err?.detail?.message ?? '创建失败', 'error')
    } finally { setBusy(false) }
  }
  return (
    <Modal title="登记接收店本地任务" onClose={onClose}
      footer={<><button className="btn btn-ghost" onClick={onClose}>取消</button>
        <button className="btn btn-primary" disabled={busy} onClick={submit}>{busy ? '提交中…' : '登记'}</button></>}>
      <div className="field"><label>岗位</label>
        <select className="input" value={postId} onChange={(ev) => setPostId(ev.target.value)}>
          {catalog.posts.filter((p) => p.store_id === 'store-2').map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </select></div>
      <div className="field"><label>任务标题</label><input className="input" value={title} onChange={(ev) => setTitle(ev.target.value)} placeholder="如：邻店午间收银支援" /></div>
      <div className="form-row-3">
        <div className="field"><label>日期</label>
          <select className="input" value={day} onChange={(ev) => setDay(Number(ev.target.value))}>{WEEKDAY_CN.map((d, i) => <option key={d} value={i}>{d}</option>)}</select></div>
        <div className="field"><label>开始</label><input className="input" type="time" value={s} onChange={(ev) => setS(ev.target.value)} /></div>
        <div className="field"><label>结束</label><input className="input" type="time" value={e} onChange={(ev) => setE(ev.target.value)} /></div>
      </div>
      <div className="small muted">任务时段用于与借调批准岗位时段做范围校验；绑定借调案请在借调详情中登记。</div>
    </Modal>
  )
}
