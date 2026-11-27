import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useAuth } from '../auth'
import { errMessage, api } from '../api'
import { Card } from '../components'

const HOME: Record<string, string> = {
  DISPATCHER: '/dispatch',
  REVIEWER: '/review',
  ADJUDICATOR: '/adjudicate',
  PUBLICATION_REVIEWER: '/publish',
  SUPERVISOR: '/changes',
  CANDIDATE: '/results',
}

const GROUPS: { title: string; items: { username: string; role: string; label: string }[] }[] = [
  {
    title: '派发员 / 复核 / 专家',
    items: [
      { username: 'dispatch.li', role: 'DISPATCHER', label: '派发员 李' },
      { username: 'dispatch.zhao', role: 'DISPATCHER', label: '派发员 赵（并发争用）' },
      { username: 'publisher.sun', role: 'PUBLICATION_REVIEWER', label: '发布复核员 孙' },
      { username: 'supervisor.zhou', role: 'SUPERVISOR', label: '评分主管 周（细则变更）' },
      { username: 'expert.wu', role: 'ADJUDICATOR', label: '裁定专家 吴' },
      { username: 'expert.qian', role: 'ADJUDICATOR', label: '裁定专家 钱' },
    ],
  },
  {
    title: '评阅人（同一人含别名账号）',
    items: [
      { username: 'reviewer.a', role: 'REVIEWER', label: '评阅人 甲（王评阅）' },
      { username: 'reviewer.b', role: 'REVIEWER', label: '评阅人 乙（陈评阅）' },
      { username: 'reviewer.c', role: 'REVIEWER', label: '评阅人 丙（刘评阅）' },
      { username: 'reviewer.d', role: 'REVIEWER', label: '评阅人 丁（周评阅）' },
      { username: 'reviewer.alias', role: 'REVIEWER', label: '评阅人甲的第二账号（同一人员）' },
    ],
  },
  {
    title: '考生',
    items: [
      { username: 'candidate.demo', role: 'CANDIDATE', label: '考生样例（C-2026-0001）' },
      { username: 'candidate.half', role: 'CANDIDATE', label: '考生半分（C-2026-0002）' },
      { username: 'candidate.edge', role: 'CANDIDATE', label: '考生边缘（C-2026-0003）' },
      { username: 'candidate.three', role: 'CANDIDATE', label: '考生三点（C-2026-0004）' },
    ],
  },
]

export function LoginPage() {
  const { login } = useAuth()
  const navigate = useNavigate()
  const [username, setUsername] = useState('dispatch.li')
  const [password, setPassword] = useState('Passw0rd!')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function submit(u = username, p = password) {
    setBusy(true)
    setError(null)
    try {
      await login(u, p)
      const me = await api.get<{ role: string }>('/api/auth/me')
      navigate(HOME[me.role] ?? '/')
    } catch (err) {
      setError(errMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="login-wrap">
      <div className="login-card">
        <Card>
          <div style={{ textAlign: 'center', marginBottom: 18 }}>
            <div className="brand-lg">盲评协作平台</div>
            <div className="brand-sub">独立双评 · 分歧第三人裁定 · 正式发布复核</div>
          </div>
          {error && <div className="alert danger" style={{ marginBottom: 12 }}>{error}</div>}
          <div className="stack">
            <div className="field">
              <label htmlFor="login-username">账号</label>
              <input
                id="login-username"
                className="input"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                autoComplete="username"
              />
            </div>
            <div className="field">
              <label htmlFor="login-password">口令</label>
              <input
                id="login-password"
                className="input"
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                autoComplete="current-password"
                onKeyDown={(e) => {
                  if (e.key === 'Enter') submit()
                }}
              />
            </div>
            <button className="btn primary" disabled={busy} onClick={() => submit()}>
              {busy ? '登录中…' : '登录'}
            </button>
          </div>
          <div className="divider" />
          <div className="small muted">
            演示账号统一口令 <span className="mono">Passw0rd!</span>，点击下方任一项即可直接登录。
          </div>
          <div className="stack" style={{ gap: 10, marginTop: 10 }}>
            {GROUPS.map((group) => (
              <div key={group.title}>
                <div className="small muted" style={{ marginBottom: 4 }}>{group.title}</div>
                <div className="account-list" style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 6 }}>
                  {group.items.map((item) => (
                    <button
                      key={item.username}
                      className="btn small"
                      disabled={busy}
                      onClick={() => submit(item.username, 'Passw0rd!')}
                    >
                      {item.label}
                    </button>
                  ))}
                </div>
              </div>
            ))}
          </div>
        </Card>
      </div>
    </div>
  )
}
