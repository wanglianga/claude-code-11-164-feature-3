import { useState, type ReactNode } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { api, type Loan, type LoanTask } from '../api'
import { useAuth } from '../auth'
import { ErrorBox, Loading, useAsync, useToast } from '../components/common'
import { ErrorDetailBox, LoanStatusBadge, ModeBadge, QualCard, SegmentRail, coordText } from '../components/LoanBits'

export default function ItineraryPage() {
  const { id } = useParams()!
  const nav = useNavigate()
  const { employee } = useAuth()
  const toast = useToast()
  const [busy, setBusy] = useState('')
  const [err, setErr] = useState<unknown>(null)
  const q = useAsync<Loan>(() => api('GET', `/loans/${id}`), [id])

  async function act(key: string, fn: () => Promise<any>, ok: string) {
    setBusy(key); setErr(null)
    try {
      await fn()
      toast(ok, 'success')
      q.reload()
    } catch (e) {
      setErr(e)
      toast((e as any)?.detail?.message ?? (e as Error).message, 'error')
    } finally {
      setBusy('')
    }
  }

  if (q.loading) return <Loading />
  if (q.error || !q.data) return <ErrorBox error={q.error} onReload={q.reload} />
  const loan = q.data
  const me = employee
  const iAmPerson = me?.id === loan.person.id
  const isRecvStaff = (me?.role === 'supervisor' || me?.role === 'lead') && me.home_store_id === loan.recv_store.id
  const canRecord = iAmPerson || isRecvStaff
  const effective = loan.status === 'effective'
  const j = loan.journey

  return (
    <div>
      <div className="page-head">
        <div>
          <div className="flex gap-8 wrap">
            <button className="btn btn-ghost btn-sm" onClick={() => nav(`/loans/${loan.id}`)}>← 审批详情</button>
            <h1 style={{ display: 'inline' }}>员工行程 · {loan.code}</h1>
            <LoanStatusBadge loan={loan} />
            <ModeBadge loan={loan} />
          </div>
          <div className="sub mt-8">
            {loan.person.name}（{loan.person.employee_no}）的跨店借调责任分段：原店 → 固定 {loan.travel_min_each} 分钟旅途 →
            接收店 {loan.recv_post?.name} → 固定 {loan.travel_min_each} 分钟返程 → 原店。四段事实分别记录，任何一段都有时间坐标与责任归属。
          </div>
        </div>
        <div className="actions">
          <button className="btn btn-ghost" onClick={() => nav('/receive')}>🏪 邻店任务系统</button>
          <button className="btn btn-primary" onClick={() => nav(`/return/${loan.id}`)}>🏠 返岗页</button>
        </div>
      </div>

      {err ? <ErrorDetailBox error={err} /> : null}

      <div className="grid grid-2" style={{ gap: 16 }}>
        <div className="card">
          <div className="card-title"><h2>行程分段与四段记录</h2>
            <span className="hint">公司时钟现在坐标 {loan.now_min}（{coordText(loan.now_min)}）</span>
          </div>
          <SegmentRail loan={loan} />

          <div className="mt-16 grid" style={{ gap: 10 }}>
            <MilestoneRow
              index={1} title="到店签到" recorded={j.arrived_text} plan={coordText(loan.segments.arrive_recv_min)}
              done={j.arrived_recv_min != null}
            >
              {effective && j.arrived_recv_min == null && canRecord && (
                <button className="btn btn-primary btn-sm" disabled={busy !== ''}
                  onClick={() => act('arrive', () => api('POST', `/loans/${loan.id}/arrive`, { note: '到接收店签到' }), '已记录到店签到')}>
                  {busy === 'arrive' ? '提交中…' : '✔ 到店签到'}
                </button>
              )}
            </MilestoneRow>

            <MilestoneRow
              index={2} title="现场接班" recorded={j.on_site_text} plan={coordText(loan.scope.rs)}
              done={j.on_site_min != null}
            >
              <span className="small muted">由接收店任务「开始/接班」动作联动记录：</span>
              {loan.tasks.filter((t) => t.status === 'claimed').map((t) => (
                <button key={t.id} className="btn btn-green btn-sm" disabled={busy !== ''}
                  onClick={() => act(`start-${t.id}`, () => api('POST', `/api/loan-tasks/${t.id}/start`, { loan_id: loan.id }), `任务 ${t.code} 现场接班已记录`)}>
                  ▶ 接班 {t.code}
                </button>
              ))}
              {loan.tasks.length === 0 && <button className="btn btn-ghost btn-sm" onClick={() => nav('/receive')}>先去登记/领取任务</button>}
            </MilestoneRow>

            <MilestoneRow
              index={3} title="工作结束" recorded={j.work_end_text} plan={coordText(loan.scope.re)}
              done={j.work_end_min != null}
            >
              <span className="small muted">由接收店任务「完成」联动，并写入自然人工时台账：</span>
              {loan.tasks.filter((t) => t.status === 'running').map((t) => (
                <button key={t.id} className="btn btn-green btn-sm" disabled={busy !== ''}
                  onClick={() => act(`done-${t.id}`, () => api('POST', `/api/loan-tasks/${t.id}/complete`, { loan_id: loan.id }), `任务 ${t.code} 工作结束已记录`)}>
                  ⏹ 结束 {t.code}
                </button>
              ))}
              {loan.tasks.some((t) => t.status === 'done') && <span className="badge badge-green">已有任务完成记录</span>}
            </MilestoneRow>

            <MilestoneRow
              index={4} title="返回原店" recorded={j.returned_text} plan={coordText(loan.segments.arrive_home_min)}
              done={j.returned_home_min != null}
            >
              {effective && j.returned_home_min == null && iAmPerson && (
                <button className="btn btn-primary btn-sm" disabled={busy !== ''}
                  onClick={() => act('return', () => api('POST', `/loans/${loan.id}/return-home`, { note: '返程回到原店' }), '已记录返回原店；原岗恢复需原店主管在返岗页确认')}>
                  🏠 记录返回原店
                </button>
              )}
              {j.returned_home_min != null && <button className="btn btn-soft btn-sm" onClick={() => nav(`/return/${loan.id}`)}>去返岗确认 →</button>}
            </MilestoneRow>
          </div>

          {j.escalated_min != null && (
            <div className="alert alert-warn mt-12 mb-0">已于 {coordText(j.escalated_min)} 联系主管：{j.escalate_reason}</div>
          )}
        </div>

        <div style={{ display: 'grid', gap: 16, alignContent: 'start' }}>
          <QualCard loan={loan} />
          <div className="card" style={{ padding: 14 }}>
            <div className="card-title"><h3>工时与历史归并口径</h3></div>
            <div className="kv">
              <dt>原班时长（只计一次）</dt><dd>{loan.natural_summary.home_shift_minutes_in_orig} 分钟（{Math.round(loan.natural_summary.home_shift_minutes_in_orig / 60)} 小时）</dd>
              <dt>借调任务分段</dt><dd>{loan.natural_summary.loan_segment_minutes} 分钟（已包含在原班内，不叠加）</dd>
              <dt>临时档案</dt><dd>{loan.profiles.length} 份（状态：{loan.profiles.map((p) => p.status).join('、') || '无'}）——不是新增员工</dd>
              <dt>身份交换</dt><dd>{loan.exchange_count} 次（token 路线）</dd>
            </div>
            <div className="small muted mt-8">{loan.natural_summary.note}</div>
            {loan.ledger.length > 0 && (
              <table className="tbl mt-12">
                <thead><tr><th>任务</th><th>时段坐标</th><th>实际分钟</th><th>路线</th></tr></thead>
                <tbody>
                  {loan.ledger.map((w) => (
                    <tr key={w.id}>
                      <td className="mono small">{w.task_id.slice(0, 10)}…</td>
                      <td className="mono small">{w.start_min}–{w.end_min}</td>
                      <td><b>{w.minutes}</b></td>
                      <td>{w.access_mode === 'local_profile' ? '本地档案' : '限时权'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
          <div className="card" style={{ padding: 14 }}>
            <div className="card-title"><h3>本案任务</h3>
              <button className="btn btn-soft btn-xs" onClick={() => nav('/receive')}>任务系统</button>
            </div>
            <TaskList tasks={loan.tasks} />
          </div>
        </div>
      </div>
    </div>
  )
}

function MilestoneRow({ index, title, recorded, plan, done, children }: {
  index: number; title: string; recorded: string | null; plan: string; done: boolean; children?: ReactNode
}) {
  return (
    <div className={`milestone-row ${done ? 'done' : ''}`}>
      <div className="milestone-no">{done ? '✓' : index}</div>
      <div style={{ flex: 1 }}>
        <div className="flex-between wrap">
          <b>{index}. {title}</b>
          <span className={`badge ${done ? 'badge-green' : 'badge-gray'}`}>{done ? `已记录 ${recorded}` : `未记录 · 计划 ${plan}`}</span>
        </div>
        <div className="flex gap-8 wrap mt-8">{children}</div>
      </div>
    </div>
  )
}

function TaskList({ tasks }: { tasks: LoanTask[] }) {
  if (tasks.length === 0) return <div className="small muted">暂无任务。</div>
  const label: Record<string, string> = { open: '待领取', claimed: '已领取', running: '进行中', done: '已完成', stopped: '已停止' }
  return (
    <div className="grid" style={{ gap: 6 }}>
      {tasks.map((t) => (
        <div key={t.id} className="flex-between wrap small" style={{ borderBottom: '1px dashed var(--line)', padding: '6px 0' }}>
          <span><b className="mono">{t.code}</b> {t.title}</span>
          <StatusBadgeLite status={t.status} label={label[t.status]} />
        </div>
      ))}
    </div>
  )
}

function StatusBadgeLite({ status, label }: { status: string; label: string }) {
  const cls = status === 'done' || status === 'claimed' ? 'badge-green' : status === 'running' ? 'badge-blue' : status === 'stopped' ? 'badge-gray' : 'badge-amber'
  return <span className={`badge ${cls}`}>{label}</span>
}
