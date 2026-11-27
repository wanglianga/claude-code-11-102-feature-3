import { useState } from 'react'
import { api, errMessage } from '../api'
import { AppShell, Badge, Card, Loading, PageHead, useApiData } from '../components'
import { useToast } from '../ui'
import type { ReviewTrialTask } from '../types'

interface TrialResponse {
  trial_tasks: ReviewTrialTask[]
}

export function ReviewTrialsPage() {
  const { data, loading, error, reload } = useApiData<TrialResponse>('/api/reviewer/trials')
  const [activeId, setActiveId] = useState<number | null>(null)
  const [score, setScore] = useState('')
  const [a, setA] = useState(true)
  const [b, setB] = useState(false)
  const [comment, setComment] = useState('')
  const [busy, setBusy] = useState(false)
  const toast = useToast()

  const active = data?.trial_tasks.find((t) => t.trial_task_id === activeId) ?? null

  function openTask(t: ReviewTrialTask) {
    setActiveId(t.trial_task_id)
    setScore(t.submitted_opinion?.score ?? '')
    setA(Boolean(t.submitted_opinion?.findings?.A ?? true))
    setB(Boolean(t.submitted_opinion?.findings?.B ?? false))
    setComment(t.submitted_opinion?.comment ?? '')
  }

  async function submit() {
    if (!active) return
    setBusy(true)
    try {
      await api.post(`/api/reviewer/trials/${active.trial_task_id}/submit`, {
        score,
        findings: { A: a, B: b },
        comment,
      })
      toast.push('ok', '试评意见已独立保存（不计入正式双评，也不产生裁定资格）')
      setActiveId(null)
      reload()
    } catch (err) {
      toast.push('error', errMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <AppShell active="/review/trials">
      <PageHead
        title="细则变更 · 对照试评"
        sub="这里的试评任务与正式双评完全隔离：试评意见独立保存、不计入正式双评；参与试评不会自动取得该点的正式裁定权。请按新细则独立判断 A/B 是否成立。"
      />
      {loading && <Card title="加载中"><Loading /></Card>}
      {error && <Card title="加载失败"><div className="alert danger">{error}</div></Card>}

      {data && (
        <div className="grid2" style={{ alignItems: 'start' }}>
          <Card title="我的试评任务" hint={`${data.trial_tasks.length} 项`}>
            {data.trial_tasks.length === 0 && <div className="empty">暂无试评任务。</div>}
            <div className="stack">
              {data.trial_tasks.map((t) => (
                <button
                  key={t.trial_task_id}
                  className="score-item"
                  style={{ textAlign: 'left', cursor: 'pointer', width: '100%' }}
                  onClick={() => openTask(t)}
                >
                  <div className="row" style={{ justifyContent: 'space-between' }}>
                    <b>{t.script_ref}</b>
                    {t.status === 'SUBMITTED' ? <Badge tone="green">已提交试评</Badge> : <Badge tone="amber">待试评</Badge>}
                  </div>
                  <div className="small muted">
                    {t.change_code} · {t.change_title} · 评分点 {t.point_key}
                  </div>
                  {t.submitted_opinion && (
                    <div className="small">
                      已给 <b className="mono">{t.submitted_opinion.score}</b> 分 · A=
                      {String(t.submitted_opinion.findings?.A)} / B=
                      {String(t.submitted_opinion.findings?.B)}
                    </div>
                  )}
                </button>
              ))}
            </div>
          </Card>

          {active ? (
            <Card
              title={`试评 · ${active.script_ref} · ${active.point_key}`}
              hint="按拟投用的新细则评分；该意见仅用于主管确认变更影响"
            >
              <div className="rule-box" style={{ marginBottom: 12 }}>
                <b>新细则：</b>{active.new_rule.criteria}
                <div className="small muted" style={{ marginTop: 4 }}>
                  上限 {String(active.new_rule.max_score ?? '6')} · 步长 {String(active.new_rule.step ?? '1')}
                  {active.new_rule.weights && (
                    <> · 权重 {Object.entries(active.new_rule.weights).map(([k, v]) => `${k}=${v}`).join(' / ')}</>
                  )}
                </div>
              </div>
              <div className="field">
                <label>匿名作答片段</label>
                <div className="answer-box">{active.answer_excerpt}</div>
              </div>
              <div className="row" style={{ gap: 18, margin: '10px 0' }}>
                <label className="check-line">
                  <input type="checkbox" checked={a} disabled={!!active.submitted_opinion} onChange={(e) => setA(e.target.checked)} />
                  细目 A（证据链）成立
                </label>
                <label className="check-line">
                  <input type="checkbox" checked={b} disabled={!!active.submitted_opinion} onChange={(e) => setB(e.target.checked)} />
                  细目 B（结论）成立
                </label>
              </div>
              <div className="field">
                <label>新细则分数（可按 2A+4B 自检：仅 A=2，仅 B=4，均成立=6）</label>
                <input className="input" value={score} disabled={!!active.submitted_opinion}
                  onChange={(e) => setScore(e.target.value)} placeholder="例如 2" />
              </div>
              <div className="field">
                <label>试评意见</label>
                <textarea className="textarea" value={comment} disabled={!!active.submitted_opinion}
                  onChange={(e) => setComment(e.target.value)} placeholder="分别说明 A/B 是否成立的依据" />
              </div>
              {active.submitted_opinion ? (
                <div className="alert ok">该试评意见已提交并独立存档，不可重复提交。</div>
              ) : (
                <button className="btn primary" disabled={busy} onClick={submit}>提交试评意见</button>
              )}
            </Card>
          ) : (
            <Card title="试评作答"><div className="empty">从左侧选择一项试评任务。</div></Card>
          )}
        </div>
      )}
    </AppShell>
  )
}
