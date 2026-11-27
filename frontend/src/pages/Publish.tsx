import { useState } from 'react'
import { api, errMessage } from '../api'
import { AppShell, Badge, Card, Loading, PageHead, PointBadge, useApiData } from '../components'
import { useToast } from '../ui'
import type { PointState, Preview, PublicationOverviewRow } from '../types'

interface Overview {
  scripts: PublicationOverviewRow[]
  rounding_rule: string
}

interface IncompleteRow {
  script_id: number
  script_ref: string
  status: string
  status_label: string
  mode: string | null
  unresolved_points: { point_key: string; title: string; status: string; status_label: string }[]
  published: string | null
}

export function PublishPage() {
  const overview = useApiData<Overview>('/api/publisher/overview')
  const incomplete = useApiData<IncompleteRow[]>('/api/publisher/incomplete')
  const toast = useToast()
  const [preview, setPreview] = useState<Preview | null>(null)
  const [activeScript, setActiveScript] = useState<number | null>(null)
  const [explanation, setExplanation] = useState('双评齐备并完成必要的第三人裁定后，先累加各点精确得分，再一次性四舍五入到整数分发布。')
  const [busy, setBusy] = useState(false)

  async function loadPreview(scriptId: number) {
    setActiveScript(scriptId)
    setBusy(true)
    try {
      const res = await api.get<Preview>(`/api/publisher/scripts/${scriptId}/preview`)
      setPreview(res)
    } catch (err) {
      toast.push('error', errMessage(err))
    } finally {
      setBusy(false)
    }
  }

  async function publish() {
    if (!activeScript) return
    setBusy(true)
    try {
      const res = await api.post<{ published_score: number; exact_total: string }>(
        `/api/publisher/scripts/${activeScript}/publish`,
        { explanation, expected_snapshot_hash: preview?.snapshot_hash ?? null },
      )
      toast.push('ok', `已发布：精确总分 ${res.exact_total} → 发布分 ${res.published_score}`)
      setPreview(null)
      overview.reload()
      incomplete.reload()
    } catch (err) {
      toast.push('error', errMessage(err))
      loadPreview(activeScript)
    } finally {
      setBusy(false)
    }
  }

  return (
    <AppShell active="/publish">
      <PageHead
        title="未齐清单与正式发布"
        sub="未齐双评或未结裁定的答卷不得发布总分；缺评分不按 0 补足。发布精度为整数分：先累加各点精确得分，再对非负总分做一次四舍五入（小数部分 <0.5 舍去、>=0.5 进 1）。"
      />
      {overview.data && (
        <div className="rule-box" style={{ marginBottom: 14 }}>
          <b>发布规则：</b>{overview.data.rounding_rule} 精确总分保留在发布记录中，供复核查看；原始评阅意见不被最终总分覆盖。
        </div>
      )}

      <div className="grid2" style={{ alignItems: 'start' }}>
        <Card title="未齐清单" hint="尚缺双评或未结裁定的答卷">
          {incomplete.loading && <Loading />}
          {incomplete.error && <div className="alert danger">{incomplete.error}</div>}
          {incomplete.data && incomplete.data.length === 0 && <div className="empty">全部答卷已齐备或已发布。</div>}
          {incomplete.data && incomplete.data.length > 0 && (
            incomplete.data.map((row) => (
              <div key={row.script_id} className="score-item" style={{ marginBottom: 10 }}>
                <div className="row" style={{ justifyContent: 'space-between' }}>
                  <div>
                    <b>{row.script_ref}</b>
                    <div className="small muted">{row.mode === 'WHOLE_SCRIPT' ? '整卷双评' : row.mode === 'SPLIT_POINTS' ? '拆点评阅' : '未派发'} · {row.status_label}</div>
                  </div>
                  <Badge tone="amber">{row.unresolved_points.length} 个未结评分点</Badge>
                </div>
                <div className="pill-list" style={{ marginTop: 8 }}>
                  {row.unresolved_points.map((p) => (
                    <Badge key={p.point_key} tone="red">{p.point_key} {p.status_label}</Badge>
                  ))}
                </div>
              </div>
            ))
          )}
        </Card>

        <Card title="全部答卷与发布状态">
          {overview.loading && <Loading />}
          {overview.error && <div className="alert danger">{overview.error}</div>}
          {overview.data && (
            <table>
              <thead>
                <tr>
                  <th>匿名卷</th>
                  <th>可发布</th>
                  <th>发布状态</th>
                  <th className="num">精确总分</th>
                  <th className="num">发布分</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {overview.data.scripts.map((row) => (
                  <tr key={row.script_id}>
                    <td>{row.script_ref}</td>
                    <td>{row.ready ? <Badge tone="green">已齐备</Badge> : <Badge tone="amber">未齐备</Badge>}</td>
                    <td>
                      {row.publication ? (
                        <Badge tone={row.publication.status === 'APPROVED' ? 'green' : 'red'}>
                          {row.publication.status === 'APPROVED' ? '已发布' : '已失效'}
                        </Badge>
                      ) : (
                        <span className="small muted">未发布</span>
                      )}
                      {row.publication?.invalidated_reason && (
                        <div className="small muted">{row.publication.invalidated_reason}</div>
                      )}
                    </td>
                    <td className="num mono">{row.publication?.exact_total ?? '—'}</td>
                    <td className="num mono">{row.publication?.published_score ?? '—'}</td>
                    <td style={{ textAlign: 'right' }}>
                      <button className="btn small" disabled={busy} onClick={() => loadPreview(row.script_id)}>
                        {row.publication?.status === 'APPROVED' ? '查看' : '发布预览'}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
      </div>

      {preview && (
        <Card
          title={`发布预览 · 答卷 #${preview.script_id}`}
          hint={preview.ready ? '确认快照后再批准发布' : '存在未齐双评或未结裁定，不可发布'}
        >
          {!preview.ready ? (
            <div className="alert warn">
              {preview.message ?? '当前不可发布'}
              <div className="pill-list" style={{ marginTop: 8 }}>
                {(preview.unresolved ?? []).map((k) => <Badge key={k} tone="red">{k} 未结</Badge>)}
              </div>
            </div>
          ) : (
            <>
              <PreviewBreakdown
                points={preview.points ?? []}
                exact={preview.exact_total ?? '—'}
                published={preview.published_score ?? 0}
                roundingNote={preview.rounding_note}
              />
              {preview.rule_change_notes && preview.rule_change_notes.length > 0 && (
                <div className="rule-change-notes">
                  <b>细则变更与成绩差异说明（将写入发布快照）</b>
                  {preview.rule_change_notes.map((n) => (
                    <div key={n.change_id} className="rule-box" style={{ marginTop: 8 }}>
                      <div><b>{n.change_code}</b> · 评分点 {n.point_key}</div>
                      <div className="small">{n.release_note}</div>
                      <div className="small muted">
                        旧整卷总分 {n.old_exact_total ?? '—'} → 当前精确总分 {n.current_exact_total ?? '—'}
                      </div>
                    </div>
                  ))}
                  <button
                    type="button"
                    className="btn small"
                    style={{ marginTop: 6 }}
                    onClick={() => setExplanation((prev) =>
                      prev.includes(preview.release_note_suggestion ?? '§')
                        ? prev
                        : `${preview.release_note_suggestion ?? ''}\n${prev}`,
                    )}
                  >
                    将变更说明填入发布解释
                  </button>
                </div>
              )}
              <div className="field" style={{ marginTop: 14 }}>
                <label>发布解释（考生可见）</label>
                <textarea className="textarea" value={explanation} onChange={(e) => setExplanation(e.target.value)} />
                <div className="small-note">解释随正式成绩一同对考生可见；评分点与评阅意见不对考生展示。</div>
              </div>
              <div className="row" style={{ marginTop: 12 }}>
                <button className="btn primary" disabled={busy} onClick={publish}>批准发布</button>
                <button className="btn" onClick={() => setPreview(null)}>关闭</button>
                {'snapshot_hash' in preview && <span className="small muted mono">快照 {preview.snapshot_hash}</span>}
              </div>
            </>
          )}
        </Card>
      )}
    </AppShell>
  )
}

function PreviewBreakdown({ points, exact, published, roundingNote }: { points: PointState[]; exact: string; published: number; roundingNote?: string }) {
  return (
    <div>
      <table>
        <thead>
          <tr>
            <th>评分点</th>
            <th>来源</th>
            <th>状态</th>
            <th className="num">精确得分</th>
            <th className="num">双评均值 / 裁定前均值</th>
          </tr>
        </thead>
        <tbody>
          {points.map((p) => (
            <tr key={p.point_key}>
              <td>{p.point_key} · {p.title}</td>
              <td className="small muted">{p.source === 'ADJUDICATION' ? '第三人裁定' : '双评均值'}</td>
              <td><PointBadge status={p.status} /></td>
              <td className="num mono">{p.effective_score ?? '—'}</td>
              <td className="num mono">{p.mean_exact ?? '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="grid3" style={{ marginTop: 12 }}>
        <div className="stat">
          <div className="label">精确总分（各点先累加）</div>
          <div className="value mono">{exact}</div>
          <div className="note">保留精确值供复核，不逐点取整</div>
        </div>
        <div className="stat">
          <div className="label">发布分（一次四舍五入）</div>
          <div className="value mono">{published}</div>
          <div className="note">{roundingNote ?? '非负总分：<0.5 舍去，≥0.5 进 1'}</div>
        </div>
      </div>
    </div>
  )
}
