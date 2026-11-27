import { useState } from 'react'
import { api, errMessage } from '../api'
import { AppShell, Badge, Card, Loading, PageHead, useApiData } from '../components'
import { useToast } from '../ui'
import type { DisputeRow } from '../types'

export function DisputesPage() {
  const { data, loading, error, reload } = useApiData<DisputeRow[]>('/api/dispatcher/disputes')
  const toast = useToast()
  const [adjudicators, setAdjudicators] = useState<
    { user_id: number; display_name: string; qualified_points: string[] }[]
  >([])
  const [picks, setPicks] = useState<Record<number, number>>({})
  const [busy, setBusy] = useState(false)

  async function loadAdjudicators() {
    try {
      const rows = await api.get<{ user_id: number; display_name: string; role: string; qualified_points: string[] }[]>(
        '/api/dispatcher/adjudicators',
      )
      setAdjudicators(rows.filter((r) => r.role === 'ADJUDICATOR' || r.qualified_points.length > 0))
    } catch (err) {
      toast.push('error', errMessage(err))
    }
  }

  async function assign(disputeId: number) {
    const id = picks[disputeId]
    if (!id) {
      toast.push('error', '请选择裁定专家')
      return
    }
    setBusy(true)
    try {
      await api.post(`/api/dispatcher/disputes/${disputeId}/assign`, { adjudicator_user_id: id })
      toast.push('ok', '已指派裁定专家')
      reload()
    } catch (err) {
      toast.push('error', errMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <AppShell active="/dispatch/disputes">
      <PageHead
        title="分歧裁定分配"
        sub="只有差值超过阈值的评分点才进入第三人裁定；专家必须未参与该点评阅并具备该点裁定资格。最后一位可用专家被两位派发员同时选择时，仅一人成功。"
        actions={<button className="btn" onClick={loadAdjudicators}>加载裁定专家</button>}
      />
      <Card title="待处理分歧" hint="按匿名卷展示，不暴露考生身份">
        {loading && <Loading />}
        {error && <div className="alert danger">{error}</div>}
        {data && data.length === 0 && <div className="empty">暂无待处理分歧。可在派发工作台推进评阅任务以产生样例。</div>}
        {data && data.length > 0 && (
          <table>
            <thead>
              <tr>
                <th>分歧</th>
                <th>评分点</th>
                <th className="num">甲分</th>
                <th className="num">乙分</th>
                <th className="num">差值</th>
                <th>范围</th>
                <th>状态</th>
                <th>指派专家</th>
              </tr>
            </thead>
            <tbody>
              {data.map((d) => (
                <tr key={d.dispute_id}>
                  <td>
                    <div><b>{d.script_ref}</b></div>
                    <div className="small muted">#{d.dispute_id}</div>
                  </td>
                  <td>
                    <div>{d.point_key}</div>
                    <div className="small muted">{d.point_title}</div>
                  </td>
                  <td className="num mono">{d.score_a}</td>
                  <td className="num mono">{d.score_b}</td>
                  <td className="num mono">{d.diff}</td>
                  <td className="small">{d.range_min} – {d.range_max}</td>
                  <td><Badge tone={d.status === 'ASSIGNED' ? 'amber' : 'blue'}>{d.status === 'ASSIGNED' ? '裁定中' : '待分配'}</Badge></td>
                  <td>
                    {d.status === 'ASSIGNED' ? (
                      <span className="small muted">已指派</span>
                    ) : (
                      <div className="row" style={{ flexWrap: 'nowrap' }}>
                        <select
                          className="select"
                          style={{ width: 140 }}
                          value={picks[d.dispute_id] ?? 0}
                          onChange={(e) => setPicks((prev) => ({ ...prev, [d.dispute_id]: Number(e.target.value) }))}
                        >
                          <option value={0}>选择专家</option>
                          {adjudicators
                            .filter((a) => a.qualified_points.includes(d.point_key))
                            .map((a) => (
                              <option key={a.user_id} value={a.user_id}>{a.display_name}</option>
                            ))}
                        </select>
                        <button className="btn small primary" disabled={busy} onClick={() => assign(d.dispute_id)}>指派</button>
                      </div>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <div className="rule-box" style={{ marginTop: 14 }}>
          裁定人不得是该点评阅人之一；平台按“人员”而非“账号”判重。同一专家同一时刻只承担一项进行中的裁定。
        </div>
      </Card>
    </AppShell>
  )
}
