import { useEffect, useState, ReactNode } from 'react'
import { api, errMessage } from './api'
import { Link } from 'react-router-dom'
import { useAuth } from './auth'
import type { SessionUser } from './types'

export function Badge({ tone = 'gray', children }: { tone?: string; children: ReactNode }) {
  return <span className={`badge ${tone}`}>{children}</span>
}

export function PointBadge({ status, label }: { status: string; label?: string }) {
  const tone = pointTone(status)
  return <Badge tone={tone}>{label ?? pointLabel(status)}</Badge>
}

export function pointTone(status: string): string {
  switch (status) {
    case 'MEAN_RESOLVED':
    case 'ADJUDICATED':
    case 'APPROVED':
    case 'PUBLISHED':
    case 'SUBMITTED':
      return 'green'
    case 'DISPUTE_OPEN':
    case 'DISPUTE_ASSIGNED':
      return 'amber'
    case 'NO_TASK':
    case 'INCOMPLETE':
    case 'CANCELLED':
      return 'red'
    case 'ONE_SUBMISSION':
    case 'DRAFT':
    case 'CLAIMED':
    case 'ASSIGNED':
    case 'INVALIDATED':
      return 'blue'
    default:
      return 'gray'
  }
}

export function pointLabel(status: string): string {
  const map: Record<string, string> = {
    MEAN_RESOLVED: '双评均值已定',
    ADJUDICATED: '已裁定',
    DISPUTE_OPEN: '分歧待分配',
    DISPUTE_ASSIGNED: '分歧裁定中',
    ONE_SUBMISSION: '仅一份有效评分',
    INCOMPLETE: '未完成',
    NO_TASK: '未派发任务',
    OPEN: '待领取',
    CLAIMED: '已领取',
    DRAFT: '暂存中',
    SUBMITTED: '已提交',
    CANCELLED: '已取消',
    APPROVED: '已批准',
    INVALIDATED: '已失效',
    ASSIGNED: '裁定中',
    STALE: '已失效',
    SUPERSEDED: '被新分歧取代',
  }
  return map[status] ?? status
}

export function Card({ title, hint, actions, children, tight }: { title?: ReactNode; hint?: ReactNode; actions?: ReactNode; children: ReactNode; tight?: boolean }) {
  return (
    <section className="card">
      {(title || actions) && (
        <header className="card-head">
          <div>
            {title && <h2>{title}</h2>}
            {hint && <div className="hint">{hint}</div>}
          </div>
          {actions && <div className="row">{actions}</div>}
        </header>
      )}
      <div className={tight ? 'card-body tight' : 'card-body'}>{children}</div>
    </section>
  )
}

export function PageHead({ title, sub, actions }: { title: string; sub?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="page-head">
      <div>
        <h1>{title}</h1>
        {sub && <div className="sub">{sub}</div>}
      </div>
      {actions && <div className="actions">{actions}</div>}
    </div>
  )
}

export function Loading() {
  return <div className="empty">加载中…</div>
}

export function ErrorBox({ message }: { message: string }) {
  return <div className="alert danger">{message}</div>
}

const NAV: Record<string, { to: string; label: string }[]> = {
  DISPATCHER: [
    { to: '/dispatch', label: '派发工作台' },
    { to: '/dispatch/qualifications', label: '资格管理' },
    { to: '/dispatch/disputes', label: '分歧裁定分配' },
  ],
  REVIEWER: [
    { to: '/review', label: '我的评阅任务' },
    { to: '/review/trials', label: '细则对照试评' },
  ],
  ADJUDICATOR: [
    { to: '/adjudicate', label: '裁定工作台' },
  ],
  PUBLICATION_REVIEWER: [
    { to: '/publish', label: '未齐清单与发布' },
  ],
  SUPERVISOR: [
    { to: '/changes', label: '细则变更与迁移' },
  ],
  CANDIDATE: [
    { to: '/results', label: '我的成绩' },
  ],
}

const ROLE_LABEL: Record<string, string> = {
  DISPATCHER: '派发员',
  REVIEWER: '评阅人',
  ADJUDICATOR: '裁定专家',
  PUBLICATION_REVIEWER: '发布复核员',
  SUPERVISOR: '评分主管',
  CANDIDATE: '考生',
}

export function AppShell({ children, active }: { children: ReactNode; active?: string }) {
  const { user, logout } = useAuth()
  if (!user) return null
  const nav = NAV[user.role] ?? []
  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">
          盲评协作平台
          <small>BLIND REVIEW</small>
        </div>
        {nav.map((item) => (
          <Link key={item.to} to={item.to} className={active === item.to ? 'active' : ''}>
            {item.label}
          </Link>
        ))}
        <div className="footer">
          {user.display_name}
          <br />
          {ROLE_LABEL[user.role] ?? user.role}
          <div style={{ marginTop: 8 }}>
            <button className="btn small" onClick={logout} style={{ width: '100%' }}>
              退出登录
            </button>
          </div>
        </div>
      </aside>
      <main className="main">{children}</main>
    </div>
  )
}

export function useApiData<T>(path: string | null): { data: T | null; error: string | null; loading: boolean; reload(): void } {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [nonce, setNonce] = useState(0)
  useEffect(() => {
    let cancelled = false
    if (!path) {
      setLoading(false)
      return
    }
    setLoading(true)
    api
      .get<T>(path)
      .then((res) => {
        if (!cancelled) {
          setData(res)
          setError(null)
        }
      })
      .catch((err) => {
        if (!cancelled) setError(errMessage(err))
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [path, nonce])
  return { data, error, loading, reload: () => setNonce((n) => n + 1) }
}

export function UserPill({ user }: { user: SessionUser }) {
  return <Badge tone="blue">{user.display_name}</Badge>
}
