import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, errMessage } from '../api'
import { AppShell, Badge, Card, Loading, PageHead, PointBadge, pointLabel, useApiData } from '../components'
import { useToast } from '../ui'
import type { Estimate, ReviewerOption, ScriptDetail, ScriptRow } from '../types'

export function DispatchPage() {
  const [selected, setSelected] = useState<number | null>(null)

  return (
    <AppShell active="/dispatch">
      <PageHead
        title="派发工作台"
        sub="选择派发方式：整卷双评（两名评阅人各完成全卷，任务少但耗时长）或拆点评阅（每点两位评阅人并行，任务多但单卷完成更快）。两种方式都要求每点独立双评，规则不变。"
      />
      <div className="grid2" style={{ alignItems: 'start' }}>
        <ScriptList selected={selected} onSelect={setSelected} />
        {selected ? (
          <ScriptPanel scriptId={selected} />
        ) : (
          <Card title="选择一份匿名单">
            <div className="empty">从左侧选择匿名卷，查看评分点、两种派发方式的预计耗时与任务拆分。</div>
          </Card>
        )}
      </div>
    </AppShell>
  )
}

function ScriptList({ selected, onSelect }: { selected: number | null; onSelect: (id: number) => void }) {
  const { data, loading, error } = useApiData<ScriptRow[]>('/api/dispatcher/scripts')
  return (
    <Card title="匿名答卷目录" hint="仅显示匿名单号，不含考生身份信息">
      {loading && <Loading />}
      {error && <div className="alert danger">{error}</div>}
      {data && (
        <table>
          <thead>
            <tr>
              <th>匿名卷</th>
              <th>状态</th>
              <th>方式</th>
              <th className="num">未结评分点</th>
            </tr>
          </thead>
          <tbody>
            {data.map((row) => (
              <tr
                key={row.script_id}
                onClick={() => onSelect(row.script_id)}
                style={{ cursor: 'pointer', background: selected === row.script_id ? '#f0f4ff' : undefined }}
              >
                <td>
                  <div style={{ fontWeight: 600 }}>{row.script_ref}</div>
                  <div className="small muted">{row.rubric}</div>
                </td>
                <td>
                  <Badge tone={row.status === 'PUBLISHED' ? 'green' : row.ready ? 'cyan' : 'gray'}>
                    {row.status_label}
                  </Badge>
                </td>
                <td className="small">{row.mode === 'WHOLE_SCRIPT' ? '整卷双评' : row.mode === 'SPLIT_POINTS' ? '拆点评阅' : '未派发'}</td>
                <td className="num">{row.unresolved.length}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  )
}

function ScriptPanel({ scriptId }: { scriptId: number }) {
  const { data, loading, error, reload } = useApiData<ScriptDetail>(`/api/dispatcher/scripts/${scriptId}`)
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const [reviewers, setReviewers] = useState<ReviewerOption[]>([])
  const [reviewerPick, setReviewerPick] = useState<Record<number, number>>({})
  const navigate = useNavigate()

  async function dispatch(mode: string) {
    if (!data) return
    setBusy(true)
    try {
      await api.post(`/api/dispatcher/scripts/${scriptId}/dispatch`, { mode })
      toast.push('ok', mode === 'WHOLE_SCRIPT' ? '已建立整卷双评任务（2 个任务）' : '已建立拆点评阅任务')
      reload()
    } catch (err) {
      toast.push('error', errMessage(err))
    } finally {
      setBusy(false)
    }
  }

  async function loadReviewers() {
    try {
      const rows = await api.get<ReviewerOption[]>('/api/dispatcher/reviewers')
      setReviewers(rows)
    } catch (err) {
      toast.push('error', errMessage(err))
    }
  }

  useEffect(() => {
    loadReviewers()
  }, [scriptId])

  async function assign(taskId: number) {
    const reviewerId = reviewerPick[taskId]
    if (!reviewerId) {
      toast.push('error', '请先选择评阅人')
      return
    }
    setBusy(true)
    try {
      await api.post(`/api/dispatcher/tasks/${taskId}/assign`, { reviewer_user_id: reviewerId })
      toast.push('ok', '任务已指派')
      reload()
    } catch (err) {
      toast.push('error', errMessage(err))
    } finally {
      setBusy(false)
    }
  }

  async function cancelTask(taskId: number) {
    const reason = window.prompt('取消原因（会记录在审计中，已提交的评分将作废）')
    if (!reason) return
    setBusy(true)
    try {
      const res = await api.post<{ voided_submission_id: number | null }>(`/api/dispatcher/tasks/${taskId}/cancel`, { reason })
      toast.push('ok', res.voided_submission_id ? `任务已取消，旧提交 #${res.voided_submission_id} 已作废` : '任务已取消')
      reload()
    } catch (err) {
      toast.push('error', errMessage(err))
    } finally {
      setBusy(false)
    }
  }

  async function replaceTask(taskId: number) {
    const reason = window.prompt('取消并重建的原因')
    if (!reason) return
    setBusy(true)
    try {
      const res = await api.post<{ task_id: number }>(`/api/dispatcher/tasks/${taskId}/replace`, { reason })
      toast.push('ok', `已取消原任务并生成新的待领取任务 #${res.task_id}`)
      reload()
    } catch (err) {
      toast.push('error', errMessage(err))
    } finally {
      setBusy(false)
    }
  }

  if (loading) return <Card title="加载中"><Loading /></Card>
  if (error) return <Card title="加载失败"><div className="alert danger">{error}</div></Card>
  if (!data) return null

  const eligible = reviewers.filter((r) => {
    if (!data) return true
    // A reviewer must hold REVIEW qualification for every point of this rubric
    // (whole-script tasks need both points, split tasks need their own point).
    return data.rubric.points.every((p) =>
      r.qualified_points.some((q) => q.subject_id === data.subject_id && q.point_key === p.point_key),
    )
  })

  return (
    <Card
      title={data.script_ref}
      hint={`${data.subject} · ${data.rubric.name} · 差值阈值 ${data.rubric.diff_threshold} 分`}
      actions={
        <>
          <button className="btn small" onClick={loadReviewers}>刷新评阅人</button>
          <button className="btn small" onClick={() => navigate('/dispatch/disputes')}>去裁定分配</button>
        </>
      }
    >
      <div className="stack">
        <div>
          <div className="small muted" style={{ marginBottom: 6 }}>评分点（上限与步长由细则给出）</div>
          <table>
            <thead>
              <tr>
                <th>评分点</th>
                <th>细则</th>
                <th className="num">上限</th>
                <th className="num">步长</th>
                <th className="num">预计分钟</th>
                <th>当前状态</th>
              </tr>
            </thead>
            <tbody>
              {data.state.points.map((p) => (
                <tr key={p.point_key}>
                  <td><b>{p.point_key}</b> {p.title}</td>
                  <td className="small muted">{p.criteria}</td>
                  <td className="num">{p.max_score}</td>
                  <td className="num">{p.step}</td>
                  <td className="num">{p.estimated_minutes ?? '—'}</td>
                  <td><PointBadge status={p.status} label={pointLabel(p.status)} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        {!data.plan && data.estimates && (
          <div className="grid2">
            <EstimateCard estimate={data.estimates.whole} onDispatch={() => dispatch('WHOLE_SCRIPT')} busy={busy} />
            <EstimateCard estimate={data.estimates.split} onDispatch={() => dispatch('SPLIT_POINTS')} busy={busy} />
          </div>
        )}

        {data.plan && (
          <>
            <div className="alert info">
              当前方式：<b>{data.plan.estimate.mode_label}</b> · 任务 {data.plan.estimate.task_count} 个 · 预计单卷完成 {data.plan.estimate.completion_minutes} 分钟。
              预计值来自各点预计评阅时间，仅用于选择派发方式，不改变双评与裁定规则。
            </div>
            <div>
              <div className="small muted" style={{ marginBottom: 6 }}>任务列表（领取 / 指派 / 暂存 / 提交 / 取消 均按状态流转）</div>
              <table>
                <thead>
                  <tr>
                    <th>#</th>
                    <th>范围</th>
                    <th>状态</th>
                    <th>评阅人</th>
                    <th>指派</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {data.tasks.map((t) => (
                    <tr key={t.task_id}>
                      <td>{t.task_no ?? t.task_id}</td>
                      <td>
                        {t.mode === 'WHOLE_SCRIPT' ? (
                          <Badge tone="cyan">整卷 · 甲/乙槽 {t.slot}</Badge>
                        ) : (
                          <>
                            <Badge tone="blue">评分点 {t.point_key}</Badge>{' '}
                            <span className="small muted">槽 {t.slot}</span>
                          </>
                        )}
                      </td>
                      <td><Badge tone={statusTone(t.status)}>{t.status_label ?? t.status}</Badge></td>
                      <td>{t.reviewer_name ?? <span className="muted small">未指派</span>}</td>
                      <td>
                        {t.status === 'OPEN' ? (
                          <div className="row" style={{ flexWrap: 'nowrap' }}>
                            <select
                              className="select"
                              style={{ width: 150 }}
                              value={reviewerPick[t.task_id] ?? 0}
                              onChange={(e) =>
                                setReviewerPick((prev) => ({ ...prev, [t.task_id]: Number(e.target.value) }))
                              }
                            >
                              <option value={0}>选择评阅人</option>
                              {eligible.map((r) => (
                                <option key={r.user_id} value={r.user_id}>
                                  {r.display_name}
                                </option>
                              ))}
                            </select>
                            <button className="btn small primary" disabled={busy} onClick={() => assign(t.task_id)}>
                              指派
                            </button>
                          </div>
                        ) : (
                          <span className="small muted">—</span>
                        )}
                      </td>
                      <td>
                        {t.status !== 'CANCELLED' ? (
                          <div className="row" style={{ flexWrap: 'nowrap' }}>
                            <button
                              className="btn small danger"
                              disabled={busy}
                              title={t.status === 'SUBMITTED' ? '取消会作废该任务已提交的评分（保留审计记录）' : undefined}
                              onClick={() => cancelTask(t.task_id)}
                            >
                              {t.status === 'SUBMITTED' ? '作废' : '取消'}
                            </button>
                            <button className="btn small" disabled={busy} onClick={() => replaceTask(t.task_id)}>
                              取消并重建
                            </button>
                          </div>
                        ) : (
                          <span className="small muted">{t.cancel_reason ?? '已取消'}</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="rule-box">
              <b>边界说明：</b>拆点评阅的任务只携带本点作答片段与该点评分细则，评阅人无法提交范围外评分点；整卷任务提交时必须覆盖全部评分点。
              取消任务后旧提交保留供审计但不再计入有效评分（评分与当前有效任务对应）。
            </div>
          </>
        )}
      </div>
    </Card>
  )
}

function statusTone(status: string): string {
  if (status === 'SUBMITTED') return 'green'
  if (status === 'CANCELLED') return 'red'
  if (status === 'OPEN') return 'gray'
  return 'blue'
}

function EstimateCard({ estimate, onDispatch, busy }: { estimate: Estimate; onDispatch: () => void; busy: boolean }) {
  return (
    <div className="stat">
      <div className="row" style={{ justifyContent: 'space-between' }}>
        <div className="label" style={{ fontWeight: 650, color: 'var(--text)', fontSize: 14 }}>
          {estimate.mode_label}
        </div>
        <button className="btn small primary" disabled={busy} onClick={onDispatch}>
          按此方式派发
        </button>
      </div>
      <div className="value">{estimate.completion_minutes} 分钟</div>
      <div className="label">预计单卷出齐双评</div>
      <div className="note">
        {estimate.task_count} 个任务 · {estimate.reviewer_slots} 个评阅席位
        {estimate.mode === 'WHOLE_SCRIPT'
          ? ' · 两名评阅人各完成全卷'
          : ' · 每点两位评阅人并行'}
      </div>
      <div className="pill-list" style={{ marginTop: 8 }}>
        {Object.entries(estimate.point_estimates).map(([key, minutes]) => (
          <Badge key={key} tone="gray">
            {key} · {minutes} 分钟
          </Badge>
        ))}
      </div>
      {estimate.eligible_shortfalls.length > 0 && (
        <div className="alert warn" style={{ marginTop: 10 }}>
          以下评分点合格评阅人不足 2 人：{estimate.eligible_shortfalls.join('、')}
        </div>
      )}
    </div>
  )
}
