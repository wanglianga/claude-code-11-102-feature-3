import { AppShell, Card, Loading, PageHead, useApiData } from '../components'

interface Result {
  script_ref: string
  published_score: number
  explanation: string
  approved_at: string | null
}

interface ResultsResponse {
  results: Result[]
  note: string
}

export function ResultsPage() {
  const { data, loading, error } = useApiData<ResultsResponse>('/api/candidate/results')
  return (
    <AppShell active="/results">
      <PageHead
        title="我的成绩"
        sub="仅显示本人已批准的正式成绩与批准解释。评分点、评阅意见与他人信息不对考生展示。"
      />
      {loading && <Card title="加载中"><Loading /></Card>}
      {error && <Card title="加载失败"><div className="alert danger">{error}</div></Card>}
      {data && (
        <Card title="正式成绩">
          {data.results.length === 0 && (
            <div className="empty">暂无已发布的正式成绩。评审与发布完成后会在此显示。</div>
          )}
          {data.results.map((r) => (
            <div key={r.script_ref} className="score-item">
              <div className="row" style={{ justifyContent: 'space-between' }}>
                <div>
                  <b>{r.script_ref}</b>
                  <div className="small muted">
                    {r.approved_at ? `发布于 ${new Date(r.approved_at).toLocaleString()}` : ''}
                  </div>
                </div>
                <div style={{ textAlign: 'right' }}>
                  <div className="mono" style={{ fontSize: 26, fontWeight: 650 }}>
                    {r.published_score}
                  </div>
                  <div className="small muted">正式发布分</div>
                </div>
              </div>
              <div className="rule-box" style={{ marginTop: 10 }}>
                <b>已批准解释：</b>
                {r.explanation}
              </div>
            </div>
          ))}
          <div className="small muted" style={{ marginTop: 12 }}>
            {data.note}
          </div>
        </Card>
      )}
    </AppShell>
  )
}
