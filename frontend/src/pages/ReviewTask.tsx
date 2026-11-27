import { useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { api, errMessage } from '../api'
import { AppShell, Card, Loading, PageHead, useApiData } from '../components'
import { useToast } from '../ui'
import type { TaskView } from '../types'

interface DraftRow {
  point_key: string
  score: string
  comment: string
}

export function ReviewTaskPage() {
  const { taskId } = useParams()
  const { data, loading, error, reload } = useApiData<TaskView>(taskId ? `/api/reviewer/tasks/${taskId}` : null)
  const toast = useToast()
  const [rows, setRows] = useState<DraftRow[] | null>(null)
  const [busy, setBusy] = useState(false)

  const effectiveRows = useMemo(() => {
    if (!data) return []
    if (rows) return rows
    return data.items.map((item) => {
      const draft = data.draft_items.find((d) => d.point_key === item.point_key)
      return {
        point_key: item.point_key,
        score: draft?.score ?? '',
        comment: draft?.comment ?? '',
      }
    })
  }, [data, rows])

  if (loading) {
    return <AppShell active="/review"><Card title="加载中"><Loading /></Card></AppShell>
  }
  if (error) {
    return (
      <AppShell active="/review">
        <PageHead title="无法打开任务" />
        <div className="alert danger">{error}</div>
        <div style={{ marginTop: 12 }}><Link to="/review">返回任务列表</Link></div>
      </AppShell>
    )
  }
  if (!data) return null

  const submitted = data.submitted
  const readOnly = submitted || data.status === 'SUBMITTED' || data.status === 'CANCELLED'

  function updateRow(pointKey: string, patch: Partial<DraftRow>) {
    setRows(
      effectiveRows.map((row) => (row.point_key === pointKey ? { ...row, ...patch } : row)),
    )
  }

  async function saveDraft() {
    setBusy(true)
    try {
      await api.post(`/api/reviewer/tasks/${data!.task_id}/draft`, {
        items: effectiveRows.map((r) => ({ point_key: r.point_key, score: r.score === '' ? null : r.score, comment: r.comment })),
      })
      toast.push('ok', '草稿已暂存')
      setRows(null)
      reload()
    } catch (err) {
      toast.push('error', errMessage(err))
    } finally {
      setBusy(false)
    }
  }

  async function submit() {
    setBusy(true)
    try {
      await api.post(`/api/reviewer/tasks/${data!.task_id}/submit`, {
        items: effectiveRows.map((r) => ({ point_key: r.point_key, score: r.score === '' ? null : r.score, comment: r.comment })),
      })
      toast.push('ok', '评分已提交，双评齐备后可查看对方匿名意见')
      reload()
    } catch (err) {
      toast.push('error', errMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <AppShell active="/review">
      <PageHead
        title={`评分任务 #${data.task_id}`}
        sub={`${data.script_ref} · ${data.mode === 'WHOLE_SCRIPT' ? '整卷双评' : '拆点评阅'} · 预计 ${data.estimated_minutes} 分钟`}
        actions={<Link to="/review"><button className="btn">返回列表</button></Link>}
      />
      {data.status === 'CANCELLED' && (
        <div className="alert danger">该任务已取消，不能再提交评分；请联系派发员重新分配。</div>
      )}
      <Card title="评分细则与匿名作答" hint="只展示本任务范围内的评分点与作答片段">
        <div className="stack">
          {data.items.map((item) => {
            const peer = data.peer_visibility.find((p) => p.point_key === item.point_key)
            const draft = effectiveRows.find((r) => r.point_key === item.point_key)
            return (
              <div key={item.point_key} className="score-item">
                <div className="row" style={{ justifyContent: 'space-between' }}>
                  <h4>
                    {item.point_key} · {item.title}
                  </h4>
                  <div className="small muted">
                    满分 {item.max_score} · 步长 {item.step}
                  </div>
                </div>
                <div className="criteria">{item.criteria}</div>
                <div className="answer" style={{ maxHeight: 180 }}>{item.excerpt}</div>
                <div className="inputs" style={{ marginTop: 12 }}>
                  <div className="field">
                    <label>分数</label>
                    <div className="stepper">
                      <button
                        className="btn small"
                        disabled={readOnly}
                        onClick={() => {
                          if (!draft) return
                          const step = Number(item.step)
                          const current = draft.score === '' ? 0 : Number(draft.score)
                          const next = Math.max(0, current - step)
                          updateRow(item.point_key, { score: String(next) })
                        }}
                      >
                        −
                      </button>
                      <input
                        className="input"
                        aria-label={`${item.point_key} 分数`}
                        disabled={readOnly}
                        value={draft?.score ?? ''}
                        placeholder="0"
                        onChange={(e) => updateRow(item.point_key, { score: e.target.value })}
                      />
                      <button
                        className="btn small"
                        disabled={readOnly}
                        onClick={() => {
                          if (!draft) return
                          const step = Number(item.step)
                          const current = draft.score === '' ? 0 : Number(draft.score)
                          const next = Math.min(Number(item.max_score), current + step)
                          updateRow(item.point_key, { score: String(next) })
                        }}
                      >
                        +
                      </button>
                    </div>
                    <div className="small-note">按 {item.step} 分步长给分，上限 {item.max_score}</div>
                  </div>
                  <div className="field">
                    <label>评阅意见</label>
                    <textarea
                      className="textarea"
                      disabled={readOnly}
                      value={draft?.comment ?? ''}
                      onChange={(e) => updateRow(item.point_key, { comment: e.target.value })}
                      placeholder="写明本点判断依据（提交后仍可保留供复核）"
                    />
                  </div>
                </div>
                {!peer?.peer_visible ? (
                  <div className="peer small muted">
                    双评尚未齐备，对方分数与意见暂不可见，以免影响独立判断。
                  </div>
                ) : (
                  <div className="peer">
                    <div className="small" style={{ fontWeight: 600, color: 'var(--info)' }}>对方匿名意见</div>
                    {peer.peers.map((p, idx) => (
                      <div className="peer-card" key={idx}>
                        <div className="label">{p.anonymous_label}</div>
                        <div className="small muted">分数 {p.score}</div>
                        <div className="body">{p.comment}</div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )
          })}
        </div>
        <div className="row" style={{ marginTop: 16 }}>
          <button className="btn" disabled={busy || readOnly} onClick={saveDraft}>
            暂存
          </button>
          <button className="btn primary" disabled={busy || readOnly} onClick={submit}>
            提交
          </button>
          {data.submitted && <span className="badge green">已提交</span>}
        </div>
      </Card>
      {data.own_submission && (
        <Card
          title={data.own_submission_status === 'VOIDED' ? '我的提交（已作废）' : '我的正式提交'}
          hint={
            data.own_submission_status === 'VOIDED'
              ? '该任务已取消或资格被撤销，这份提交不再计入评分，但仍保留以供复核。'
              : '原始意见在最终总分发布后仍保留'
          }
        >
          <table>
            <thead>
              <tr>
                <th>评分点</th>
                <th className="num">分数</th>
                <th>意见</th>
              </tr>
            </thead>
            <tbody>
              {data.own_submission.map((item) => (
                <tr key={item.point_key}>
                  <td>{item.point_key}</td>
                  <td className="num mono">{item.score}</td>
                  <td>{item.comment}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}
    </AppShell>
  )
}
