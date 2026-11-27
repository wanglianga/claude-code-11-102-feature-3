import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { api, errMessage } from '../api'
import { AppShell, Badge, Card, Loading, PageHead, useApiData } from '../components'
import { useToast } from '../ui'

interface DisputeDetail {
  dispute_id: number
  script_id: number
  script_ref: string
  point_key: string
  point_title: string | null
  criteria: string | null
  range_min: string
  range_max: string | null
  status: string
  assigned_to_me: boolean
  answer_excerpt: string
  opinions: { anonymous_label: string; score: string; comment: string; submitted_at: string | null }[]
  final_score: string | null
  reason: string | null
}

interface MyDispute {
  dispute_id: number
  script_ref: string
  point_key: string
  point_title: string | null
  score_a: string
  score_b: string
  diff: string
}

export function AdjudicatePage() {
  const { data, loading, error } = useApiData<{ assigned: MyDispute[] }>('/api/adjudicator/queue')
  return (
    <AppShell active="/adjudicate">
      <PageHead
        title="裁定工作台"
        sub="只有在双评差值超过阈值时，才由未参与该点评阅的专家结合原作答与两份匿名意见作出最终裁定。裁定必须在该点评分范围内并写明理由。"
      />
      {loading && <Card title="加载中"><Loading /></Card>}
      {error && <Card title="加载失败"><div className="alert danger">{error}</div></Card>}
      {data && (
        <Card title="我当前承担的裁定">
          {data.assigned.length === 0 && <div className="empty">暂无指派给你的裁定事项。</div>}
          {data.assigned.length > 0 && (
            <table>
              <thead>
                <tr>
                  <th>匿名卷</th>
                  <th>评分点</th>
                  <th className="num">甲分</th>
                  <th className="num">乙分</th>
                  <th className="num">差值</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {data.assigned.map((d) => (
                  <tr key={d.dispute_id}>
                    <td>{d.script_ref}</td>
                    <td>{d.point_key} · {d.point_title}</td>
                    <td className="num mono">{d.score_a}</td>
                    <td className="num mono">{d.score_b}</td>
                    <td className="num mono">{d.diff}</td>
                    <td style={{ textAlign: 'right' }}>
                      <Link to={`/adjudicate/${d.dispute_id}`}>
                        <button className="btn small primary">开始裁定</button>
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
      )}
    </AppShell>
  )
}

export function AdjudicateDetailPage() {
  const { disputeId } = useParams()
  const { data, loading, error, reload } = useApiData<DisputeDetail>(disputeId ? `/api/adjudicator/disputes/${disputeId}` : null)
  const toast = useToast()
  const [score, setScore] = useState('')
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)

  if (loading) return <AppShell active="/adjudicate"><Card title="加载中"><Loading /></Card></AppShell>
  if (error) {
    return (
      <AppShell active="/adjudicate">
        <PageHead title="无法打开裁定事项" />
        <div className="alert danger">{error}</div>
        <div style={{ marginTop: 12 }}><Link to="/adjudicate">返回</Link></div>
      </AppShell>
    )
  }
  if (!data) return null
  const range = Number(data.range_max ?? 0)

  async function submit() {
    if (!data) return
    setBusy(true)
    try {
      const res = await api.post<{ script_ready: boolean }>(`/api/adjudicator/disputes/${data.dispute_id}/adjudicate`, {
        final_score: score,
        reason,
      })
      toast.push('ok', `裁定已提交${res.script_ready ? '，全卷评分齐备，可进入发布复核' : ''}`)
      reload()
    } catch (err) {
      toast.push('error', errMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <AppShell active="/adjudicate">
      <PageHead
        title={`裁定事项 #${data.dispute_id}`}
        sub={`${data.script_ref} · 评分点 ${data.point_key} ${data.point_title ?? ''}`}
        actions={<Link to="/adjudicate"><button className="btn">返回列表</button></Link>}
      />
      <div className="grid2" style={{ alignItems: 'start' }}>
        <Card title="作答原文（匿名单）">
          <div className="answer">{data.answer_excerpt}</div>
          {data.criteria && (
            <div className="rule-box" style={{ marginTop: 12 }}>
              <b>评分细则：</b>{data.criteria}
              <div style={{ marginTop: 6 }}>
                裁定范围：{data.range_min} – {data.range_max}（上限来自细则，不写死）
              </div>
            </div>
          )}
        </Card>
        <Card title="两份匿名评阅意见">
          <div className="stack">
            {data.opinions.map((o, idx) => (
              <div className="peer-card" key={idx} style={{ background: '#f7f9fc', border: '1px solid #e6eaf2', borderRadius: 8, padding: '10px 12px' }}>
                <div className="row" style={{ justifyContent: 'space-between' }}>
                  <Badge tone="cyan">{o.anonymous_label}</Badge>
                  <span className="mono">{o.score}</span>
                </div>
                <div className="small" style={{ marginTop: 6 }}>{o.comment}</div>
              </div>
            ))}
          </div>
          <div className="divider" />
          {data.status === 'ADJUDICATED' ? (
            <div className="alert ok">
              本点已完成裁定：{data.final_score} 分
              <div className="small" style={{ marginTop: 6 }}>理由：{data.reason}</div>
            </div>
          ) : (
            <div className="stack">
              <div className="field">
                <label>最终裁定分（{data.range_min} – {data.range_max}）</label>
                <div className="row">
                  <input className="input" style={{ maxWidth: 140 }} value={score} onChange={(e) => setScore(e.target.value)} placeholder="例如 3" />
                  <input
                    type="range"
                    min={Number(data.range_min)}
                    max={range}
                    step={0.5}
                    value={score === '' ? Number(data.range_min) : Number(score)}
                    onChange={(e) => setScore(e.target.value)}
                    style={{ flex: 1 }}
                  />
                </div>
              </div>
              <div className="field">
                <label>裁定理由</label>
                <textarea className="textarea" value={reason} onChange={(e) => setReason(e.target.value)} placeholder="说明为何取该分数（至少 5 个字符）" />
              </div>
              <button className="btn primary" disabled={busy || !data.assigned_to_me} onClick={submit}>
                {data.assigned_to_me ? '提交裁定' : '只有被指派的专家可提交'}
              </button>
            </div>
          )}
        </Card>
      </div>
    </AppShell>
  )
}
