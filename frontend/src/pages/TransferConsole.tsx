import { useState } from 'react'
import { get, TRANSFER_STATUS_COLOR } from '../api'
import { useAuth } from '../auth'
import { Banner, Card, Empty, Loading, StatusPill, useAsync } from '../components/ui'
import { TransferDetail } from '../components/TransferPanel'

// 跨刊转投办理台：按角色列出相关转投，选中查看详情（含材料范围/许可/缺口/两刊状态/下一步/收据）。
export default function TransferConsole() {
  const { user } = useAuth()
  const [sel, setSel] = useState<number | null>(null)

  const listPath = user?.role === 'author' ? '/transfer/mine'
    : user?.role === 'chief' ? '/transfer/chief/overview'
    : user?.role === 'reviewer' ? '/transfer/reviewer/consents'
    : '/transfer/target/queue'

  const list = useAsync<{ transfers: any[] }>(() => get(listPath), [listPath])
  const editorList = useAsync<{ transfers: any[] }>(
    () => (user?.role === 'editor' ? get('/transfer/source/queue') : Promise.resolve({ transfers: [] as any[] })),
    [listPath]
  )

  if (!user) return <Loading />
  const merged = user.role === 'editor'
    ? dedupeById([...(list.data?.transfers || []), ...(editorList.data?.transfers || [])])
    : (list.data?.transfers || [])
  const selected = sel ?? merged[0]?.id ?? null

  return (
    <div>
      <div className="page-head">
        <h1>跨刊转投办理台</h1>
        <p>同一出版组内两刊交接，采用<strong>预接收（转投冻结）协议</strong>：原刊冻结 → 目标只读核查 → 有期限条件接收承诺 → 原刊关闭回执 → 目标激活。任一时刻同一作品至多一家刊物在办正式审稿；给编辑的保密意见固定不转。</p>
      </div>
      {(list.error || editorList.error) && <Banner kind="error">{list.error || editorList.error}</Banner>}
      {(list.loading && !list.data) ? <Loading /> : merged.length === 0 ? (
        <Card><Empty text={user.role === 'author' ? '当前没有您发起的转投。可在稿件详情页发起跨刊转投。'
          : user.role === 'reviewer' ? '当前没有需要您许可的评审报告转交。'
          : '当前没有与您相关的跨刊转投办理。'} /></Card>
      ) : (
        <div className="grid-main-side">
          <div>
            {selected && <TransferDetail id={selected} role={user.role as any} />}
          </div>
          <div className="sticky-side">
            <Card title={`相关转投（${merged.length}）`}>
              <div className="item-list">
                {merged.map((t: any) => (
                  <div key={t.id} className="item-card" style={selected === t.id ? { borderColor: 'var(--brand)' } : undefined}
                    onClick={() => setSel(t.id)}>
                    <div className="ic-top">
                      <div className="small muted mono">{t.source_journal?.name} → {t.target_journal?.name}</div>
                      <StatusPill label={t.status_label} color={TRANSFER_STATUS_COLOR[t.status]} />
                    </div>
                    <div className="ic-meta"><span>转投#{t.id}</span><span>作品 {t.work_ref}</span>
                      {t.target_manuscript_code && <span>目标稿 {t.target_manuscript_code}</span>}</div>
                  </div>
                ))}
              </div>
            </Card>
          </div>
        </div>
      )}
    </div>
  )
}

function dedupeById(arr: any[]) {
  const seen = new Set<number>()
  return arr.filter((x) => (seen.has(x.id) ? false : (seen.add(x.id), true)))
}
