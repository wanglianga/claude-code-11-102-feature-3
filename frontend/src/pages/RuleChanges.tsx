import { useMemo, useState } from 'react'
import { api, errMessage } from '../api'
import {
  AppShell, Badge, Card, Loading, PageHead, useApiData,
} from '../components'
import { useToast } from '../ui'
import type {
  RuleChangeDetail, SupervisorBoard, SupervisorOptions,
} from '../types'

const STATUS_TONE: Record<string, string> = {
  DRAFT: 'gray',
  TRIAL_OPEN: 'blue',
  TRIAL_RETURNED: 'red',
  TRIAL_CLOSED: 'amber',
  APPROVED: 'cyan',
  COMPLETED: 'green',
}

export function RuleChangesPage() {
  const board = useApiData<SupervisorBoard>('/api/supervisor/board')
  const options = useApiData<SupervisorOptions>('/api/supervisor/options')
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [showCreate, setShowCreate] = useState(false)

  return (
    <AppShell active="/changes">
      <PageHead
        title="评分细则变更 · 对照试评 · 迁移"
        sub="主管先试评确认影响，再批准明确适用的迁移计划；不能直接编辑规则让总分自行跳变。试评独立于正式双评，映射必须证明“不新增判断、旧细目足够”，否则受影响意见重新双评。"
        actions={
          <button className="btn primary" onClick={() => setShowCreate((v) => !v)}>
            {showCreate ? '返回列表' : '＋ 新建变更申请'}
          </button>
        }
      />

      {showCreate && options.data && (
        <CreateChangeForm
          options={options.data}
          onCreated={(id) => {
            setShowCreate(false)
            setSelectedId(id)
            board.reload()
          }}
        />
      )}

      {!showCreate && (
        <>
          <Card title="仍需主管处理的事项" hint={`${board.data?.pending_count ?? 0} 项`}>
            {board.loading && <Loading />}
            {board.data && board.data.todos.length === 0 && <div className="empty">暂无待处理事项。</div>}
            <div className="stack">
              {board.data?.todos.map((t, i) => (
                <div key={i} className={`todo-row sev-${t.severity}`}>
                  <Badge tone={t.severity === 'danger' ? 'red' : t.severity === 'warning' ? 'amber' : 'blue'}>
                    {t.kind}
                  </Badge>
                  <span style={{ flex: 1 }}>{t.message}</span>
                  {t.case_id !== undefined && (
                    <button className="btn small" onClick={() => setSelectedId(t.change_id)}>
                      打开 {t.code}
                    </button>
                  )}
                </div>
              ))}
            </div>
          </Card>

          <Card title="细则变更申请" hint="申请注明科目、评分点、适用场次、判断条件/权重变化与生效范围">
            {board.loading && <Loading />}
            {board.error && <div className="alert danger">{board.error}</div>}
            <table>
              <thead>
                <tr>
                  <th>编号 / 标题</th><th>评分点</th><th>状态</th>
                  <th className="num">场次</th><th className="num">迁移进度</th><th></th>
                </tr>
              </thead>
              <tbody>
                {board.data?.changes.map((c) => (
                  <tr key={c.id}>
                    <td><b>{c.code}</b><div className="small muted">{c.title}</div></td>
                    <td><Badge tone="blue">{c.point_key}</Badge></td>
                    <td><Badge tone={STATUS_TONE[c.status] ?? 'gray'}>{c.status_label}</Badge></td>
                    <td className="num">{c.scope_count}</td>
                    <td className="num">{c.case_count ? `${c.done_count}/${c.case_count}` : '—'}</td>
                    <td style={{ textAlign: 'right' }}>
                      <button className="btn small primary" onClick={() => setSelectedId(c.id)}>办理</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>

          {selectedId && (
            <ChangeDetail
              id={selectedId}
              onClose={() => setSelectedId(null)}
              onChanged={() => board.reload()}
            />
          )}
        </>
      )}
    </AppShell>
  )
}

// ---------------------------------------------------------------------------
function CreateChangeForm({ options, onCreated }: { options: SupervisorOptions; onCreated: (id: number) => void }) {
  const toast = useToast()
  const [title, setTitle] = useState('')
  const [subjectId, setSubjectId] = useState(options.subjects.find((s) => s.code === 'SUB-AB6')?.id ?? options.subjects[0]?.id)
  const subject = options.subjects.find((s) => s.id === subjectId)
  const [rubricId, setRubricId] = useState<number | undefined>(subject?.rubrics[0]?.id)
  const rubric = subject?.rubrics.find((r) => r.id === rubricId) ?? subject?.rubrics[0]
  const [pointKey, setPointKey] = useState('ABX')
  const point = rubric?.points.find((p) => p.point_key === pointKey) ?? rubric?.points[0]
  const [summary, setSummary] = useState('')
  const [scopeText, setScopeText] = useState('首批材料完整场次')
  const [scope, setScope] = useState<number[]>([])
  const [detailKeys, setDetailKeys] = useState('A,B')
  const [oldW, setOldW] = useState('3,3')
  const [newW, setNewW] = useState('2,4')
  const [changedCond, setChangedCond] = useState('')
  const [conditionChanged, setConditionChanged] = useState(false)
  const [proof, setProof] = useState(
    '新规则只调整权重，不改变各细目的成立条件，也不新增判断；旧意见已分别保存这些细目判定，旧细目足以表达新分数。',
  )
  const [noNewJudgment, setNoNewJudgment] = useState(true)
  const [busy, setBusy] = useState(false)

  const keyList = detailKeys.split(',').map((s) => s.trim()).filter(Boolean)
  const weightObj = (vals: string) => {
    const parts = vals.split(',').map((s) => s.trim())
    return Object.fromEntries(keyList.map((k, i) => [k, parts[i] ?? '0']))
  }

  const scopeScripts = options.scripts.filter((s) => s.subject_id === subjectId)

  async function submit() {
    if (!rubric || !point) return
    setBusy(true)
    try {
      const weightsNew = weightObj(newW)
      const payload = {
        title: title || `${point.point_key} 细则调整申请`,
        subject_id: subjectId,
        rubric_id: rubric.id,
        point_key: point.point_key,
        change_summary: summary || `申请调整 ${point.point_key} 的判断条件/权重，先试评确认影响再迁移。`,
        changed_conditions: conditionChanged
          ? (changedCond.split(',').map((s) => s.trim()).filter(Boolean) || keyList.slice(0, 1))
          : [],
        weight_change: { old: weightObj(oldW), new: weightsNew },
        effective_scope: scopeText,
        scope_session_ids: scope,
        new_rule: {
          criteria: point.criteria + ` 【拟调整】新权重 ${Object.entries(weightsNew).map(([k, v]) => `${k}=${v}`).join('/')}，上限仍 ${point.max_score}。`,
          max_score: point.max_score,
          step: point.step,
          weights: weightsNew,
        },
        mapping_spec: {
          detail_keys: keyList,
          formula: 'weighted_flags',
          weights: weightsNew,
          cap: point.max_score,
          step: point.step,
          no_new_judgment: noNewJudgment && !conditionChanged,
          proof: conditionChanged ? '判断条件已变化，原映射应失效，只能重新评阅。' : proof,
        },
      }
      const res = await api.post<{ id: number }>('/api/supervisor/changes', payload)
      toast.push('ok', '变更申请已创建')
      onCreated(res.id)
    } catch (err) {
      toast.push('error', errMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Card title="新建细则变更申请" hint="注明科目、评分点、适用场次、改变的判断条件或权重及生效范围">
      <div className="form-grid">
        <div className="field"><label>标题</label><input className="input" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="例如 ABX 权重 3/3 → 2/4" /></div>
        <div className="field">
          <label>科目</label>
          <select className="input" value={subjectId} onChange={(e) => { setSubjectId(Number(e.target.value)); setScope([]) }}>
            {options.subjects.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </select>
        </div>
        <div className="field">
          <label>细则</label>
          <select className="input" value={rubric?.id} onChange={(e) => setRubricId(Number(e.target.value))}>
            {subject?.rubrics.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
          </select>
        </div>
        <div className="field">
          <label>评分点</label>
          <select className="input" value={point?.point_key} onChange={(e) => setPointKey(e.target.value)}>
            {rubric?.points.map((p) => <option key={p.point_key} value={p.point_key}>{p.point_key} · {p.title}</option>)}
          </select>
        </div>
      </div>

      <div className="field"><label>改变说明（判断条件 / 权重）</label>
        <textarea className="textarea" value={summary} onChange={(e) => setSummary(e.target.value)} /></div>
      <div className="field"><label>生效范围描述</label>
        <input className="input" value={scopeText} onChange={(e) => setScopeText(e.target.value)} /></div>

      <div className="form-grid">
        <div className="field"><label>细目键（逗号分隔）</label>
          <input className="input" value={detailKeys} onChange={(e) => setDetailKeys(e.target.value)} /></div>
        <div className="field"><label>旧权重（与细目对应，逗号分隔）</label>
          <input className="input" value={oldW} onChange={(e) => setOldW(e.target.value)} /></div>
        <div className="field"><label>新权重</label>
          <input className="input" value={newW} onChange={(e) => setNewW(e.target.value)} /></div>
        <div className="field"><label>条件发生变化的细目（逗号分隔，可空）</label>
          <input className="input" value={changedCond} onChange={(e) => setChangedCond(e.target.value)} placeholder="例如 A" /></div>
      </div>
      <label className="check-line" style={{ marginBottom: 8 }}>
        <input type="checkbox" checked={conditionChanged} onChange={(e) => setConditionChanged(e.target.checked)} />
        新规则改变了某些细目的“成立条件”（勾选后原细目映射将失效，只能重评）
      </label>
      <label className="check-line" style={{ marginBottom: 8 }}>
        <input type="checkbox" checked={noNewJudgment} disabled={conditionChanged}
          onChange={(e) => setNoNewJudgment(e.target.checked)} />
        证明：新规则不新增判断，且旧细目足以表达新分
      </label>
      <div className="field"><label>映射充分性证明</label>
        <textarea className="textarea" value={conditionChanged ? '条件已变化，旧判定不能直接映射。' : proof}
          disabled={conditionChanged} onChange={(e) => setProof(e.target.value)} /></div>

      <div className="field">
        <label>适用场次（匿名卷，可多选）</label>
        <div className="scope-grid">
          {scopeScripts.map((s) => (
            <label key={s.script_id} className={`scope-chip ${scope.includes(s.script_id) ? 'on' : ''}`}>
              <input type="checkbox" checked={scope.includes(s.script_id)}
                onChange={() => setScope((prev) => prev.includes(s.script_id) ? prev.filter((x) => x !== s.script_id) : [...prev, s.script_id])} />
              {s.script_ref}
            </label>
          ))}
        </div>
      </div>
      <button className="btn primary" disabled={busy || scope.length === 0} onClick={submit}>
        {busy ? '提交中…' : '创建申请（草稿）'}
      </button>
    </Card>
  )
}

// ---------------------------------------------------------------------------
function ChangeDetail({ id, onClose, onChanged }: { id: number; onClose: () => void; onChanged: () => void }) {
  const { data, loading, error, reload } = useApiData<RuleChangeDetail>(`/api/supervisor/changes/${id}`)
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const [reviewerIds, setReviewerIds] = useState<number[]>([])
  const [returnReason, setReturnReason] = useState('')
  const [closeSummary, setCloseSummary] = useState('')
  const [approvalNote, setApprovalNote] = useState('试评影响已确认，批准按计划投用新细则并迁移受影响意见。')
  const [mappingApproved, setMappingApproved] = useState(true)
  const [strategy, setStrategy] = useState<'AUTO' | 'MAPPING' | 'RETRIAL'>('AUTO')
  const [overrides, setOverrides] = useState<Record<number, string>>({})
  const [addScript, setAddScript] = useState<number | ''>('')

  const options = useApiData<SupervisorOptions>('/api/supervisor/options')

  async function act(fn: () => Promise<unknown>, ok: string) {
    setBusy(true)
    try {
      await fn()
      toast.push('ok', ok)
      reload()
      onChanged()
    } catch (err) {
      toast.push('error', errMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const reviewerOptions = options.data?.reviewers ?? []
  const outOfScopeScripts = useMemo(
    () => (options.data?.scripts ?? []).filter((s) => !data?.scope_session_ids.includes(s.script_id)),
    [options.data, data],
  )

  if (loading) return <Card title="变更详情"><Loading /></Card>
  if (error || !data) return <Card title="变更详情"><div className="alert danger">{error ?? '未找到'}</div></Card>

  const d = data

  return (
    <div className="stack">
      <Card
        title={<span>{d.code} · {d.title}</span>}
        hint={`${d.subject_name ?? ''} · 评分点 ${d.point_key}`}
        actions={<button className="btn small" onClick={onClose}>关闭详情</button>}
      >
        <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
          <Badge tone={STATUS_TONE[d.status] ?? 'gray'}>{d.status_label}</Badge>
          {d.mapping_approved && <Badge tone="green">细目映射已获准</Badge>}
          <Badge tone="blue">适用 {d.scope_scripts.length} 场</Badge>
        </div>
        <p style={{ marginTop: 10 }}>{d.change_summary}</p>
        <div className="kv"><span>改变的判断条件</span><b>{d.changed_conditions.length ? d.changed_conditions.join('、') : '无（仅权重/表述）'}</b></div>
        {d.weight_change && (
          <div className="kv"><span>权重变化</span><b className="mono">
            {Object.entries(d.weight_change.old ?? {}).map(([k, v]) => `${k}:${v}`).join(' / ')}
            {'  →  '}
            {Object.entries(d.weight_change.new ?? {}).map(([k, v]) => `${k}:${v}`).join(' / ')}
          </b></div>
        )}
        <div className="kv"><span>生效范围</span><span>{d.effective_scope}</span></div>
        <div className="kv"><span>旧细则</span><span className="small">{d.old_rule?.criteria}</span></div>
        <div className="kv"><span>新细则</span><span className="small">{d.new_rule?.criteria}</span></div>
      </Card>

      {/* Trial actions */}
      {(d.status === 'DRAFT' || d.status === 'TRIAL_RETURNED') && (
        <Card title="安排对照试评" hint="选择独立评阅人，对同一批资料完整作答按新细则试评">
          <div className="scope-grid">
            {reviewerOptions.map((u) => (
              <label key={u.user_id} className={`scope-chip ${reviewerIds.includes(u.user_id) ? 'on' : ''}`}>
                <input type="checkbox" checked={reviewerIds.includes(u.user_id)}
                  onChange={() => setReviewerIds((p) => p.includes(u.user_id) ? p.filter((x) => x !== u.user_id) : [...p, u.user_id])} />
                {u.display_name}
              </label>
            ))}
          </div>
          <button className="btn primary" disabled={busy || reviewerIds.length === 0} style={{ marginTop: 10 }}
            onClick={() => act(
              () => api.post(`/api/supervisor/changes/${d.id}/trial/start`, { reviewer_user_ids: reviewerIds }),
              '试评已开放',
            )}>
            {d.status === 'TRIAL_RETURNED' ? '重新开放新一轮试评' : '开放试评'}
          </button>
        </Card>
      )}

      {d.status === 'TRIAL_OPEN' && (
        <Card title="试评进行中 · 主管核对后可退回或完成">
          <div className="field"><label>退回原因（退回后试评意见仍保留）</label>
            <input className="input" value={returnReason} onChange={(e) => setReturnReason(e.target.value)} placeholder="例如：试评尺度不一致，请补充依据" /></div>
          <div className="row">
            <button className="btn danger" disabled={busy || returnReason.trim().length < 3}
              onClick={() => act(
                () => api.post(`/api/supervisor/changes/${d.id}/trial/return`, { reason: returnReason }),
                '已退回试评',
              )}>退回试评</button>
            <button className="btn primary" disabled={busy}
              onClick={() => act(
                () => api.post(`/api/supervisor/changes/${d.id}/trial/close`, { trial_summary: closeSummary || null }),
                '试评完成，可批准',
              )}>完成试评并进入批准</button>
          </div>
          <div className="field" style={{ marginTop: 8 }}><label>试评结论摘要（可选）</label>
            <input className="input" value={closeSummary} onChange={(e) => setCloseSummary(e.target.value)} /></div>
        </Card>
      )}

      {/* Trial comparison */}
      {d.rounds.length > 0 && (
        <Card title="对照试评记录（独立保存，不计入正式双评）">
          {d.rounds.map((r) => (
            <div key={r.round_id} style={{ marginBottom: 14 }}>
              <div className="row" style={{ gap: 8 }}>
                <b>第 {r.round_no} 轮</b>
                <Badge tone={r.status === 'CLOSED' ? 'green' : r.status === 'RETURNED' ? 'red' : 'blue'}>
                  {r.status === 'CLOSED' ? '已完成' : r.status === 'RETURNED' ? '已退回' : '进行中'}
                </Badge>
                {r.return_reason && <span className="small" style={{ color: 'var(--danger,#c0392b)' }}>退回原因：{r.return_reason}</span>}
              </div>
              <table>
                <thead><tr><th>场次</th><th>试评人</th><th>判定 A/B</th><th className="num">试评新分</th><th>意见</th></tr></thead>
                <tbody>
                  {r.tasks.map((t) => (
                    <tr key={t.trial_task_id}>
                      <td>{t.script_ref}</td>
                      <td className="small">{t.reviewer_name}</td>
                      <td className="mono small">
                        {t.opinion ? `A=${String(t.opinion.findings?.A)} B=${String(t.opinion.findings?.B)}` : '—'}
                      </td>
                      <td className="num mono">{t.opinion?.score ?? '未交'}</td>
                      <td className="small muted">{t.opinion?.comment ?? ''}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ))}
        </Card>
      )}

      {/* Two-route plan preview — authoritative before approval/cut-over.
          After cut-over the case tables below carry the preserved old values. */}
      {d.status !== 'APPROVED' && d.status !== 'COMPLETED' && (
      <Card
        title="迁移计划 · 两条路线在同一批作答上的结果"
        hint="映射少占评阅时间但以“不新增判断、旧细目充分”为前提；重评可核查原判定，但需等待新双评与分歧处理"
      >
        <div className="rule-box" style={{ marginBottom: 10 }}>
          全局映射可用性：
          {d.plan_preview.mapping_global_valid
            ? <Badge tone="green">可用（条件未变、证明齐备）</Badge>
            : <Badge tone="red">{d.plan_preview.mapping_global_reason ?? '不可用'}</Badge>}
          <span className="small muted" style={{ marginLeft: 8 }}>
            共 {d.plan_preview.opinion_count} 份旧独立意见：可映射 {d.plan_preview.mappable_count}，
            不可映射 {d.plan_preview.unmappable_count}；全部重评需 {d.plan_preview.retrial_tasks_if_full_retrial} 个新评任务。
          </span>
        </div>
        {d.plan_preview.scripts.map((s) => (
          <div key={s.script_id} className="script-plan">
            <b>{s.script_ref}</b>
            <table>
              <thead>
                <tr><th>旧独立意见来源</th><th>旧 A/B 细目</th><th className="num">旧分</th>
                  <th>映射路线（新分/原因）</th><th>重评路线</th>{d.status === 'TRIAL_CLOSED' && <th>批准路线</th>}</tr>
              </thead>
              <tbody>
                {s.opinions.map((o) => (
                  <tr key={o.origin_item_id}>
                    <td className="small">#{o.origin_item_id} {o.reviewer_name ?? ''}</td>
                    <td className="mono small">
                      {o.old_findings ? `A=${String(o.old_findings.A)} B=${String(o.old_findings.B)}` : '缺少细目'}
                    </td>
                    <td className="num mono">{o.old_score}</td>
                    <td>
                      {o.mapping.eligible
                        ? <><Badge tone="green">{o.mapping.new_score} 分</Badge><div className="small muted">由细目直接换算</div></>
                        : <><Badge tone="red">不可映射</Badge><div className="small" style={{ maxWidth: 280 }}>{o.mapping.reason}</div></>}
                    </td>
                    <td className="small">+{o.retrial.needed_new_tasks} 个独立新评任务，等待新双评/分歧</td>
                    {d.status === 'TRIAL_CLOSED' && (
                      <td>
                        <select className="input small-input"
                          value={overrides[o.origin_item_id] ?? ''}
                          onChange={(e) => setOverrides((p) => ({ ...p, [o.origin_item_id]: e.target.value }))}>
                          <option value="">按总策略（{o.mapping.eligible ? '映射' : '重评'}）</option>
                          <option value="MAPPING" disabled={!o.mapping.eligible}>强制映射</option>
                          <option value="RETRIAL">重新评阅</option>
                        </select>
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ))}

        {d.status === 'TRIAL_CLOSED' && (
          <div className="approve-box">
            <div className="row" style={{ gap: 14, flexWrap: 'wrap' }}>
              <label className="check-line">
                <input type="checkbox" checked={mappingApproved} onChange={(e) => setMappingApproved(e.target.checked)} />
                批准细目映射（含“不新增判断、旧细目充分”证明）
              </label>
              <label className="small">总策略
                <select className="input" style={{ marginLeft: 6 }} value={strategy}
                  onChange={(e) => setStrategy(e.target.value as 'AUTO' | 'MAPPING' | 'RETRIAL')}>
                  <option value="AUTO">可映射则映射，否则重评（推荐）</option>
                  <option value="MAPPING">全部映射（不可映射项会被拒绝）</option>
                  <option value="RETRIAL">全部重新评阅</option>
                </select>
              </label>
            </div>
            <div className="field" style={{ marginTop: 8 }}><label>批准意见（留痕）</label>
              <textarea className="textarea" value={approvalNote} onChange={(e) => setApprovalNote(e.target.value)} /></div>
            <button className="btn primary" disabled={busy || approvalNote.trim().length < 5}
              onClick={() => {
                const routes: Record<number, string> = {}
                Object.entries(overrides).forEach(([k, v]) => { if (v) routes[Number(k)] = v })
                act(() => api.post(`/api/supervisor/changes/${d.id}/approve`, {
                  approval_note: approvalNote, mapping_approved: mappingApproved,
                  default_route: strategy, routes,
                }), '已批准投用：旧规则未提交任务被冻结，可执行迁移')
              }}>
              批准投用并生成迁移项
            </button>
          </div>
        )}
      </Card>
      )}

      {/* Post-approval scope + cases */}
      {(d.status === 'APPROVED' || d.status === 'COMPLETED') && (
        <>
          <Card title="批准后的适用场次" hint="可追加场次；尚未开始切换的场次可移除，已切换场次不可移出">
            <div className="pill-list">
              {d.scope_scripts.map((s) => {
                const c = d.cases.find((x) => x.script_id === s.script_id)
                const removable = !c || c.status === 'PENDING'
                return (
                  <span key={s.script_id} className="scope-chip on">
                    {s.script_ref}
                    {removable && (
                      <button className="chip-x" title="移出生效范围" disabled={busy}
                        onClick={() => act(
                          () => api.post(`/api/supervisor/changes/${d.id}/scope`, { add_script_ids: [], remove_script_ids: [s.script_id] }),
                          '已移除该场次',
                        )}>×</button>
                    )}
                  </span>
                )
              })}
            </div>
            <div className="row" style={{ marginTop: 10 }}>
              <select className="input" style={{ maxWidth: 320 }} value={addScript}
                onChange={(e) => setAddScript(e.target.value ? Number(e.target.value) : '')}>
                <option value="">追加未在范围内的场次…</option>
                {outOfScopeScripts.map((s) => <option key={s.script_id} value={s.script_id}>{s.script_ref}</option>)}
              </select>
              <button className="btn" disabled={busy || addScript === ''}
                onClick={() => act(
                  () => api.post(`/api/supervisor/changes/${d.id}/scope`, { add_script_ids: [addScript], remove_script_ids: [] }),
                  '已追加场次并冻结其旧任务',
                ).then(() => setAddScript(''))}>追加</button>
            </div>
          </Card>

          {d.cases.map((c) => (
            <Card key={c.case_id}
              title={`${c.script_ref} · 迁移切换`}
              hint={`方案状态 ${caseStatusLabel(c.status)}`}
              actions={c.status !== 'DONE'
                ? <button className="btn primary small" disabled={busy}
                  onClick={() => act(
                    () => api.post(`/api/supervisor/changes/${d.id}/scripts/${c.script_id}/start`, {}),
                    '已执行本点切换并重算双评分歧',
                  )}>
                  {c.status === 'PENDING' ? '执行本点切换' : '刷新/收尾迁移'}
                </button>
                : <Badge tone="green">迁移完成</Badge>}>
              <div className="row" style={{ gap: 16, flexWrap: 'wrap', marginBottom: 8 }}>
                <span className="small">旧整卷精确总分：<b className="mono">{c.old_exact_total ?? '—'}</b></span>
                <span className="small">新整卷精确总分：<b className="mono">{c.new_exact_total ?? '待双评齐备'}</b></span>
                {c.score_delta && <Badge tone={Number(c.score_delta) < 0 ? 'red' : Number(c.score_delta) > 0 ? 'green' : 'gray'}>
                  分差 {Number(c.score_delta) > 0 ? '+' : ''}{c.score_delta}
                </Badge>}
                {c.point_state && <Badge tone="amber">{c.point_state.status}</Badge>}
              </div>
              <table>
                <thead><tr><th>旧意见</th><th>旧细目/分</th><th>路线</th><th>状态</th><th className="num">新候选分</th><th>操作/任务</th></tr></thead>
                <tbody>
                  {c.items.map((i) => (
                    <tr key={i.migration_item_id}>
                      <td className="small">#{i.origin_item_id} {i.reviewer_name ?? ''}</td>
                      <td className="small mono">
                        {i.old_findings ? `A=${String(i.old_findings.A)} B=${String(i.old_findings.B)} ` : '无细目 '}
                        / {i.old_score}
                      </td>
                      <td>
                        {c.status === 'PENDING' && i.state !== 'APPLIED' ? (
                          <select className="input small-input" value={i.route} disabled={busy}
                            onChange={(e) => act(
                              () => api.post(`/api/supervisor/migration-items/${i.migration_item_id}/route`, { route: e.target.value }),
                              '路线已更新',
                            )}>
                            <option value="MAPPING" disabled={!i.mappable}>映射</option>
                            <option value="RETRIAL">重评</option>
                          </select>
                        ) : i.route_label}
                      </td>
                      <td>
                        <Badge tone={i.state === 'BLOCKED_WITHDRAWN' ? 'red' : i.state === 'APPLIED' ? 'green' : 'amber'}>
                          {itemStateLabel(i.state)}
                        </Badge>
                        {i.block_reason && <div className="small" style={{ maxWidth: 260, color: 'var(--danger,#c0392b)' }}>{i.block_reason}</div>}
                      </td>
                      <td className="num mono">{i.candidate_score ?? i.mapping_score ?? '—'}</td>
                      <td className="small">
                        {i.retrial_task_id && <>重评任务 #{i.retrial_task_id}（{i.retrial_task_status ?? '待领取/提交'}），评阅人在“我的评阅任务”领取</>}
                        {i.candidate_submission_id && <span className="muted">正式新意见 #{i.candidate_submission_id}</span>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {c.release_note && <div className="rule-box" style={{ marginTop: 10 }}><b>发布说明：</b>{c.release_note}</div>}
            </Card>
          ))}
        </>
      )}
    </div>
  )
}

function caseStatusLabel(s: string): string {
  return s === 'PENDING' ? '待切换（旧结果仍有效）' : s === 'STARTED' ? '已切换·等待新双评/分歧' : '已完成'
}
function itemStateLabel(s: string): string {
  const map: Record<string, string> = {
    PENDING: '待切换',
    BLOCKED_WITHDRAWN: '原意见已撤销·须改重评',
    RETRIAL_OPEN: '重评进行中',
    RETRIAL_SUBMITTED: '重评已提交·待双评/分歧',
    APPLIED: '已形成新细则正式意见',
  }
  return map[s] ?? s
}
