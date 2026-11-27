import { useState } from 'react'
import { api, errMessage } from '../api'
import { AppShell, Badge, Card, Loading, PageHead, useApiData } from '../components'
import { useToast } from '../ui'

interface QualRow {
  id: number
  user_id: number
  user_name: string | null
  subject: string | null
  point_key: string
  capability: string
  revoked_at: string | null
  revoked_reason: string | null
}

interface SubjectRow { id: number; code: string; name: string }
interface ReviewerRow { user_id: number; display_name: string; person_id: number }
interface ExpertRow { user_id: number; display_name: string }

export function QualificationsPage() {
  const quals = useApiData<QualRow[]>('/api/dispatcher/qualifications')
  const subjects = useApiData<SubjectRow[]>('/api/dispatcher/subjects')
  const reviewers = useApiData<ReviewerRow[]>('/api/dispatcher/reviewers')
  const experts = useApiData<ExpertRow[]>('/api/dispatcher/adjudicators')
  const toast = useToast()
  const [form, setForm] = useState({ user_id: 0, subject_id: 0, point_key: 'P1', capability: 'REVIEW' })
  const [busy, setBusy] = useState(false)
  const [revokeForm, setRevokeForm] = useState({
    user_id: 0,
    subject_id: 0,
    point_key: 'P1',
    capability: 'REVIEW',
    reason: '资格复核发现利益冲突',
  })

  async function grant() {
    setBusy(true)
    try {
      await api.post('/api/dispatcher/qualifications', form)
      toast.push('ok', '资格已授予/恢复')
      quals.reload()
    } catch (err) {
      toast.push('error', errMessage(err))
    } finally {
      setBusy(false)
    }
  }

  async function revoke() {
    setBusy(true)
    try {
      const res = await api.post<{ revoked_tasks: number[]; affected_scripts: number[] }>(
        `/api/dispatcher/qualifications/revoke?subject_id=${revokeForm.subject_id}&point_key=${revokeForm.point_key}&user_id=${revokeForm.user_id}&capability=${revokeForm.capability}`,
        { reason: revokeForm.reason },
      )
      toast.push(
        'ok',
        `资格已撤销；受影响任务 ${res.revoked_tasks.length} 个，答卷 ${res.affected_scripts.join('、') || '无'}`,
      )
      quals.reload()
    } catch (err) {
      toast.push('error', errMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <AppShell active="/dispatch/qualifications">
      <PageHead
        title="资格管理"
        sub="评阅与裁定资格按“科目 + 评分点 + 能力”限定。撤销评阅资格会立即阻止该评阅人继续暂存/提交，其未提交任务被取消，已提交评分不再有效。"
      />
      <div className="grid2" style={{ alignItems: 'start' }}>
        <Card title="授予资格">
          <div className="stack">
            <div className="field">
              <label>人员账号</label>
              <select className="select" value={form.user_id} onChange={(e) => setForm({ ...form, user_id: Number(e.target.value) })}>
                <option value={0}>选择评阅人</option>
                {(reviewers.data ?? []).map((r) => (
                  <option key={r.user_id} value={r.user_id}>{r.display_name}（person {r.person_id}）</option>
                ))}
              </select>
            </div>
            <div className="field">
              <label>科目</label>
              <select className="select" value={form.subject_id} onChange={(e) => setForm({ ...form, subject_id: Number(e.target.value) })}>
                <option value={0}>选择科目</option>
                {(subjects.data ?? []).map((s) => (
                  <option key={s.id} value={s.id}>{s.name}</option>
                ))}
              </select>
            </div>
            <div className="row">
              <div className="field" style={{ flex: 1 }}>
                <label>评分点</label>
                <input className="input" value={form.point_key} onChange={(e) => setForm({ ...form, point_key: e.target.value })} />
              </div>
              <div className="field" style={{ flex: 1 }}>
                <label>能力</label>
                <select className="select" value={form.capability} onChange={(e) => setForm({ ...form, capability: e.target.value })}>
                  <option value="REVIEW">评阅</option>
                  <option value="ADJUDICATE">裁定</option>
                </select>
              </div>
            </div>
            <button className="btn primary" disabled={busy} onClick={grant}>授予 / 恢复资格</button>
          </div>
        </Card>
        <Card title="撤销资格" hint="撤销后立即生效，未提交任务被取消">
          <div className="stack">
            <div className="field">
              <label>人员账号</label>
              <select className="select" value={revokeForm.user_id} onChange={(e) => setRevokeForm({ ...revokeForm, user_id: Number(e.target.value) })}>
                <option value={0}>选择账号</option>
                {(reviewers.data ?? []).map((r) => (
                  <option key={r.user_id} value={r.user_id}>{r.display_name}</option>
                ))}
                {(experts.data ?? []).map((e) => (
                  <option key={`e${e.user_id}`} value={e.user_id}>{e.display_name}（专家）</option>
                ))}
              </select>
            </div>
            <div className="row">
              <div className="field" style={{ flex: 1 }}>
                <label>科目</label>
                <select className="select" value={revokeForm.subject_id} onChange={(e) => setRevokeForm({ ...revokeForm, subject_id: Number(e.target.value) })}>
                  <option value={0}>选择科目</option>
                  {(subjects.data ?? []).map((s) => (
                    <option key={s.id} value={s.id}>{s.name}</option>
                  ))}
                </select>
              </div>
              <div className="field" style={{ flex: 1 }}>
                <label>评分点</label>
                <input className="input" value={revokeForm.point_key} onChange={(e) => setRevokeForm({ ...revokeForm, point_key: e.target.value })} />
              </div>
            </div>
            <div className="field">
              <label>资格类型</label>
              <select
                className="select"
                value={revokeForm.capability}
                onChange={(e) => setRevokeForm({ ...revokeForm, capability: e.target.value })}
              >
                <option value="REVIEW">评阅资格（取消其任务并作废其提交）</option>
                <option value="ADJUDICATE">裁定资格（释放其进行中的裁定事项）</option>
              </select>
            </div>
            <div className="field">
              <label>撤销理由</label>
              <input className="input" value={revokeForm.reason} onChange={(e) => setRevokeForm({ ...revokeForm, reason: e.target.value })} />
            </div>
            <button className="btn danger" disabled={busy} onClick={revoke}>撤销资格</button>
          </div>
        </Card>
      </div>
      <Card title="资格清单">
        {quals.loading && <Loading />}
        {quals.error && <div className="alert danger">{quals.error}</div>}
        {quals.data && (
          <table>
            <thead>
              <tr>
                <th>人员</th>
                <th>科目</th>
                <th>评分点</th>
                <th>能力</th>
                <th>状态</th>
              </tr>
            </thead>
            <tbody>
              {quals.data.map((q) => (
                <tr key={q.id}>
                  <td>{q.user_name}</td>
                  <td>{q.subject}</td>
                  <td className="mono">{q.point_key}</td>
                  <td>{q.capability === 'ADJUDICATE' ? '裁定' : '评阅'}</td>
                  <td>
                    {q.revoked_at ? (
                      <Badge tone="red">已撤销</Badge>
                    ) : (
                      <Badge tone="green">有效</Badge>
                    )}
                    {q.revoked_reason && <div className="small muted">{q.revoked_reason}</div>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </AppShell>
  )
}
