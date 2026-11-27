import { useState } from 'react'
import { Link } from 'react-router-dom'
import { api, errMessage } from '../api'
import { AppShell, Badge, Card, Loading, PageHead, useApiData } from '../components'
import { useToast } from '../ui'

interface ReviewerTaskRow {
  task_id: number
  script_ref: string
  mode: string
  mode_label: string
  point_key: string | null
  covered_points: string[]
  status: string
  status_label: string
  estimated_minutes: number
  draft_saved_at: string | null
}

interface OpenScript {
  script_id: number
  script_ref: string
  point_estimates: Record<string, number>
  tasks: { task_id: number; slot: string; point_key: string | null; covered_points: string[]; estimated_minutes: number }[]
}

interface Dashboard {
  user: { id: number; display_name: string }
  open_tasks: OpenScript[]
  my_tasks: ReviewerTaskRow[]
}

export function ReviewerPage() {
  const { data, loading, error, reload } = useApiData<Dashboard>('/api/reviewer/dashboard')
  const toast = useToast()
  const [busy, setBusy] = useState(false)

  async function claim(taskId: number) {
    setBusy(true)
    try {
      await api.post(`/api/reviewer/tasks/${taskId}/claim`)
      toast.push('ok', '任务已领取，可进入评分')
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
        title="我的评阅任务"
        sub="双评提交前，双方互不可见对方分数和意见。整卷任务覆盖全卷评分点；拆点任务只显示本点作答片段与细则。同一人不能用两个账号完成同点评阅。"
      />
      {loading && <Card title="加载中"><Loading /></Card>}
      {error && <Card title="加载失败"><div className="alert danger">{error}</div></Card>}
      {data && (
        <>
          <Card title="待领取任务" hint="按资格过滤，只显示你可领取的任务">
            {data.open_tasks.length === 0 && <div className="empty">暂无符合条件的待领取任务。</div>}
            {data.open_tasks.map((script) => (
              <div key={script.script_id} style={{ marginBottom: 16 }}>
                <div style={{ fontWeight: 600, marginBottom: 6 }}>{script.script_ref}</div>
                <table>
                  <thead>
                    <tr>
                      <th>任务</th>
                      <th>范围</th>
                      <th className="num">预计分钟</th>
                      <th></th>
                    </tr>
                  </thead>
                  <tbody>
                    {script.tasks.map((t) => (
                      <tr key={t.task_id}>
                        <td>#{t.task_id} · 槽 {t.slot}</td>
                        <td>
                          {t.point_key ? (
                            <Badge tone="blue">评分点 {t.point_key}</Badge>
                          ) : (
                            <Badge tone="cyan">整卷（{t.covered_points.join('、')}）</Badge>
                          )}
                        </td>
                        <td className="num">{t.estimated_minutes}</td>
                        <td style={{ textAlign: 'right' }}>
                          <button className="btn small primary" disabled={busy} onClick={() => claim(t.task_id)}>
                            领取
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ))}
          </Card>

          <Card title="我的任务" hint="暂存 → 提交 → 双评齐备后可见对方意见">
            {data.my_tasks.length === 0 && <div className="empty">暂无已领取任务。</div>}
            {data.my_tasks.length > 0 && (
              <table>
                <thead>
                  <tr>
                    <th>任务</th>
                    <th>范围</th>
                    <th>方式</th>
                    <th>状态</th>
                    <th>暂存时间</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {data.my_tasks.map((t) => (
                    <tr key={t.task_id}>
                      <td>#{t.task_id} · {t.script_ref}</td>
                      <td>
                        {t.point_key ? (
                          <Badge tone="blue">{t.point_key}</Badge>
                        ) : (
                          <Badge tone="cyan">整卷</Badge>
                        )}
                      </td>
                      <td className="small">{t.mode_label}</td>
                      <td><Badge tone={statusTone(t.status)}>{t.status_label}</Badge></td>
                      <td className="small muted">{t.draft_saved_at ? new Date(t.draft_saved_at).toLocaleString() : '—'}</td>
                      <td style={{ textAlign: 'right' }}>
                        {t.status !== 'SUBMITTED' && t.status !== 'CANCELLED' ? (
                          <Link to={`/review/${t.task_id}`}>
                            <button className="btn small primary">进入评分</button>
                          </Link>
                        ) : t.status === 'SUBMITTED' ? (
                          <Link to={`/review/${t.task_id}`}>
                            <button className="btn small">查看</button>
                          </Link>
                        ) : (
                          <span className="small muted">已取消</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Card>
        </>
      )}
    </AppShell>
  )
}

function statusTone(status: string): string {
  if (status === 'SUBMITTED') return 'green'
  if (status === 'CANCELLED') return 'red'
  if (status === 'OPEN') return 'gray'
  return 'blue'
}
