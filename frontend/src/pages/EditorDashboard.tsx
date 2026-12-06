import { useNavigate } from 'react-router-dom'
import { get, MS_STATUS_COLOR } from '../api'
import { Banner, Empty, Loading, StatusPill, useAsync } from '../components/ui'

export default function EditorDashboard() {
  const nav = useNavigate()
  const { data, loading, error } = useAsync<{ manuscripts: any[] }>(() => get('/editor/manuscripts'), [])
  const srcTransfers = useAsync<{ transfers: any[] }>(() => get('/transfer/source/queue'), [])
  const tgtTransfers = useAsync<{ transfers: any[] }>(() => get('/transfer/target/queue'), [])
  const needsAction = (srcTransfers.data?.transfers || []).filter((t: any) => t.needs_source_action)
  const targetInbox = (tgtTransfers.data?.transfers || []).filter((t: any) =>
    ['frozen', 'target_checking', 'commitment', 'awaiting_activation'].includes(t.status))
  return (
    <div>
      <div className="page-head">
        <h1>责任编辑工作台</h1>
        <p>仅显示当前分派给我的稿件；责任编辑变更后，原编辑的访问权限即时回收。</p>
      </div>
      {needsAction.length > 0 && (
        <Banner kind="warn">有 {needsAction.length} 项跨刊转投需您明确处理（解冻或按既有决定关闭）。前往
          <a href="#/transfer"> 跨刊转投办理台 </a>。</Banner>
      )}
      {targetInbox.length > 0 && (
        <Banner kind="info">目标刊转入箱：{targetInbox.length} 项待办理（只读核查 / 条件接收承诺 / 激活）。前往
          <a href="#/transfer"> 跨刊转投办理台 </a>。</Banner>
      )}
      {error && <Banner kind="error">{error}</Banner>}
      {loading ? <Loading /> : !data?.manuscripts.length ? <Empty text="当前没有分派给我的稿件。" /> : (
        <div className="item-list">
          {data.manuscripts.map((m) => (
            <div key={m.id} className="item-card" onClick={() => nav(`/editor/manuscripts/${m.id}`)}>
              <div className="ic-top">
                <div>
                  <div className="small muted mono">{m.code} · {m.direction}</div>
                  <div className="ic-title">{m.title}</div>
                </div>
                <StatusPill label={m.status_label} color={MS_STATUS_COLOR[m.status]} />
              </div>
              <div className="ic-meta">
                <span>作者：{m.author_real_name}（{m.author_institution}）</span>
                <span>轮次状态：{m.latest_round_label || '尚未开轮'}</span>
                <span>有效报告：{m.formal_report_count}</span>
              </div>
              <div className="ic-tags">
                <StatusPill label={m.anonymity_findings?.length ? '有匿名发现' : '匿名材料待检/已过'} color={m.anonymity_findings?.length ? 'orange' : 'blue'} />
                <span className="btn btn-secondary btn-sm">进入编务处理 →</span>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
