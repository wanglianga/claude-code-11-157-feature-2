import { useState } from 'react'
import { post, put, get, errText, TRANSFER_STATUS_COLOR, CHECK_OUTCOME_LABELS } from '../api'
import { Banner, Button, Card, Empty, Loading, Modal, StatusPill, useAsync } from './ui'
import { FigureList } from './Figures'

// 跨刊转投详情：并列呈现材料转交范围、审稿人许可、字段缺口、两刊办理状态、作者下一步、收据账本。
// 角色不同 → view.my_role = source_editor / target_editor / （作者视图不含 my_role）

const SCOPE_ORDER = ['body', 'identity', 'author_reports', 'confidential']

function ScopeTable({ scope }: { scope: any[] }) {
  const ordered = SCOPE_ORDER.map((k) => scope.find((s) => s.key === k)).filter(Boolean)
  return (
    <div className="table-wrap">
      <table className="data">
        <thead><tr><th>材料范围</th><th>是否转交</th><th>作者同意</th><th>说明</th></tr></thead>
        <tbody>
          {ordered.map((s: any) => (
            <tr key={s.key}>
              <td><strong>{s.label}</strong></td>
              <td>{s.key === 'confidential'
                ? <StatusPill label="固定不转" color="red" />
                : s.included ? <StatusPill label="计划转交" color="blue" /> : <StatusPill label="不转交" color="gray" />}</td>
              <td>{s.consent_required
                ? (s.consent_given ? <StatusPill label="已同意" color="green" /> : <StatusPill label="未同意" color="orange" />)
                : <span className="muted small">—</span>}</td>
              <td className="small muted">{s.note || (s.key === 'author_reports' ? '另需原审稿人对指定目标刊单独许可' : '')}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function ConsentLedger({ consents, targetName }: { consents: any[]; targetName?: string }) {
  if (!consents?.length) return <Empty text="本次计划未包含评审意见转交。" />
  return (
    <div className="table-wrap">
      <table className="data">
        <thead><tr><th>报告</th><th>原审稿人许可</th><th>目标刊处置</th><th>要点</th></tr></thead>
        <tbody>
          {consents.map((c: any) => (
            <tr key={c.id}>
              <td className="mono">报告#{c.report_id} <div className="small muted">{c.report?.alias || ''}</div></td>
              <td>
                {c.revoked_at ? <StatusPill label={`已撤回 ${c.revoked_at.slice(0, 10)}`} color="red" />
                  : c.granted ? <StatusPill label={`已许可 ${targetName || ''}`} color="green" />
                  : <StatusPill label="待审稿人许可" color="orange" />}
                {c.revoke_reason && <div className="small" style={{ color: 'var(--red)' }}>{c.revoke_reason}</div>}
              </td>
              <td>{c.decision === 'adopted' ? <StatusPill label="目标刊沿用" color="green" />
                : c.decision === 'declined' ? <StatusPill label="目标刊不沿用" color="gray" />
                : <StatusPill label="未决定" color="gray" />}
                {c.decision_note && <div className="small muted">{c.decision_note}</div>}</td>
              <td className="small">
                {c.report
                  ? <div><span className="muted">{c.report.public_summary}</span>
                    {c.report.points?.map((p: any) => <div key={p.id} className="small">{p.code}：{p.content}</div>)}</div>
                  : <span style={{ color: 'var(--orange)' }}>{c.withheld_reason || '内容未获许可，不送出'}</span>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function ReceiptLedger({ receipts }: { receipts: any[] }) {
  if (!receipts?.length) return <Empty text="暂无收据。" />
  return (
    <div className="timeline">
      {receipts.map((r: any) => (
        <div key={r.id} className="tl-item">
          <div className="tl-time">#{r.seq_no} · {r.at.replace('T', ' ')} · {r.from_journal} → {r.to_journal}</div>
          <div className="tl-title">{r.kind_label}
            {r.delivery_state === 'lost' && <StatusPill label="回执丢失" color="red" />}
            {r.kind === 'duplicate_delivery' && <StatusPill label="重复包·幂等" color="orange" />}</div>
          {r.detail && <div className="tl-detail">{r.detail}</div>}
        </div>
      ))}
    </div>
  )
}

function CheckLedger({ checks }: { checks: any[] }) {
  if (!checks?.length) return <Empty text="暂无核查记录。" />
  return (
    <div className="table-wrap">
      <table className="data">
        <thead><tr><th>刊物</th><th>核查</th><th>结果</th><th>材料</th><th>说明</th></tr></thead>
        <tbody>
          {checks.map((c: any) => (
            <tr key={c.id}>
              <td>{c.journal_name}</td>
              <td className="small">{c.kind_label}{c.checked_by_name ? <div className="muted">{c.checked_by_name}</div> : null}</td>
              <td><StatusPill label={CHECK_OUTCOME_LABELS[c.outcome] || c.outcome}
                color={c.outcome === 'completed' ? 'green' : c.outcome === 'retained_unused' ? 'orange' : 'blue'} /></td>
              <td>{c.material_state === 'incomplete' ? <StatusPill label="尚缺" color="orange" /> : <StatusPill label="完整" color="green" />}</td>
              <td className="small muted">{c.note}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function GapsList({ fields, note }: { fields: string[]; note?: string }) {
  if (!fields?.length) return <Banner kind="success">目标刊必填字段当前齐备。</Banner>
  return (
    <div>
      <Banner kind="warn">尚缺字段（系统标清缺口，不伪装完整）：</Banner>
      <div className="pill-row">{fields.map((f: string) => <StatusPill key={f} label={f} color="orange" />)}</div>
      {note && <div className="small muted mt-8">{note}</div>}
    </div>
  )
}

function TopBar({ d }: { d: any }) {
  const srcClosed = d.source_closed_at
  const tgtActive = d.status === 'active'
  return (
    <div className="transfer-flow">
      <div className={`tf-node ${srcClosed ? 'done' : 'active'}`}>
        <div className="tf-journal">{d.source_journal?.name}</div>
        <div className="tf-state">{srcClosed ? '已转投关闭（不复活）' : d.status === 'failed' ? '冻结/未成' : '在办归属'}</div>
      </div>
      <div className="tf-arrow">→ 协议：预接收 →</div>
      <div className={`tf-node ${tgtActive ? 'done' : d.status === 'commitment' ? 'active' : ''}`}>
        <div className="tf-journal">{d.target_journal?.name}</div>
        <div className="tf-state">{tgtActive ? `已激活 · ${d.target_manuscript_code}` : d.status === 'commitment' ? '条件接收承诺（有期限）' : '只读核查 / 待接收'}</div>
      </div>
    </div>
  )
}

export function TransferDetail({ id, role, onChanged, embedded }: {
  id: number; role: 'author' | 'editor' | 'reviewer' | 'chief'; onChanged?: () => void; embedded?: boolean
}) {
  const m = useAsync<any>(() => get(`/transfer/${id}`), [id])
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState<{ kind: string; text: string } | null>(null)
  const [modal, setModal] = useState<null | { title: string; kind: string }>(null)
  const [reason, setReason] = useState('')

  const run = async (fn: () => Promise<any>, ok?: string) => {
    setBusy(true); setNotice(null)
    try { await fn(); if (ok) setNotice({ kind: 'success', text: ok }); await m.reload(); onChanged?.() }
    catch (e) { setNotice({ kind: 'error', text: errText(e) }) } finally { setBusy(false) }
  }

  if (m.loading || !m.data) return <Loading />
  const d = m.data
  const my = d.my_role || (role === 'author' ? 'author' : role === 'reviewer' ? 'reviewer' : 'none')
  return (
    <div>
      {!embedded && (
        <div className="page-head">
          <div className="flex-between">
            <h1 style={{ fontSize: 20 }}>跨刊转投办理 · {d.source_journal?.name} → {d.target_journal?.name}</h1>
            <StatusPill label={d.status_label} color={TRANSFER_STATUS_COLOR[d.status]} />
          </div>
          <p className="mono">转投#{d.id} · 作品 {d.work_ref} · 源轮次#{d.source_round_id} · 稿件类型：{d.target_manuscript_type || '—'}</p>
        </div>
      )}
      {notice && <Banner kind={notice.kind === 'success' ? 'success' : 'error'}>{notice.text}</Banner>}

      <Card title="两刊办理状态（同一作品至多一家在办正式审稿）">
        <TopBar d={d} />
        {d.timing && (
          <div className="small muted mt-8">
            无在办正规审稿时段：<strong>{d.timing.no_active_window_days} 日</strong>（{d.timing.no_active_window_note}）；
            两刊已做核查合计 <strong>{d.timing.checks_done_total}</strong> 项
            {d.timing.checks_by_journal && <>（{Object.entries(d.timing.checks_by_journal).map(([k, v]) => `${k} ${v}`).join('、')}）</>}
            {d.timing.frozen_days > 0 && <>；冻结期 <strong>{d.timing.frozen_days}</strong> 日</>}
          </div>
        )}
        {d.needs_source_action && <Banner kind="warn">需原刊编辑明确处理：解冻或按既有终结决定关闭；不会由超时自动发出新的学术结论。</Banner>}
        {d.fail_reason && <Banner kind="error">转投未成：{d.fail_reason}</Banner>}
        {d.commitment_deadline && d.status === 'commitment' && (
          <div className="small">条件接收承诺截止：<strong>{d.commitment_deadline.replace('T', ' ')}</strong>{d.expired && <StatusPill label="已过期" color="red" />}
            <div className="muted">{d.commitment_terms}</div></div>
        )}
      </Card>

      <div className="grid-2">
        <Card title="材料转交范围（保密意见固定不转）">
          <ScopeTable scope={d.scope} />
          {my === 'author' && d.can?.edit_consents && (
            <AuthorConsentEditor d={d} run={run} busy={busy} setNotice={setNotice} />
          )}
        </Card>
        <Card title="字段缺口（按目标刊必填字段核对）">
          <GapsList fields={d.missing_fields} note={d.report_scope_note} />
          <hr className="divider" />
          <div className="small muted">目标刊稿件类型：{(d.target_journal?.manuscript_types || []).join('、')}<br />
            必填字段：{(d.target_journal?.required_fields || []).join('、')}</div>
        </Card>
      </div>

      <Card title="审稿人许可账本（作者同意不能替代原审稿人针对目标刊的单独许可）">
        <ConsentLedger consents={d.report_consents} targetName={d.target_journal?.name} />
      </Card>

      {my === 'reviewer' && (
        <ReviewerConsentPanel d={d} run={run} busy={busy} />
      )}
      {my === 'target_editor' && (
        <TargetPanel d={d} run={run} busy={busy} modal={modal} setModal={setModal} />
      )}
      {my === 'source_editor' && (
        <SourcePanel d={d} run={run} busy={busy} setModal={setModal} />
      )}
      {my === 'author' && (
        <AuthorPanel d={d} run={run} busy={busy} setModal={setModal} />
      )}

      <div className="grid-2">
        <Card title="两刊已做核查（未采用记录亦保留，不宣称零成本）"><CheckLedger checks={d.checks} /></Card>
        <Card title="收据账本（两刊互传）"><ReceiptLedger receipts={d.receipts} /></Card>
      </div>

      {my === 'author' && d.next_steps?.length > 0 && (
        <Card title="作者下一步"><ol style={{ lineHeight: 2, margin: 0, paddingLeft: 20 }}>
          {d.next_steps.map((s: string, i: number) => <li key={i}>{s}</li>)}
        </ol></Card>
      )}
      {my === 'target_editor' && d.next_steps?.length > 0 && (
        <Card title="目标刊下一步"><ol style={{ lineHeight: 2, margin: 0, paddingLeft: 20 }}>
          {d.next_steps.map((s: string, i: number) => <li key={i}>{s}</li>)}
        </ol></Card>
      )}
      {my === 'chief' && (
        <Card title="主编总览（编务领导视角，只读）">
          <Banner kind="info">主编可并列查看源/目标两侧状态；操作以“回执丢失”演示为主，正式办理仍由各刊责任编辑执行。</Banner>
          <div className="small">
            源刊侧核查 {d.source_editor_view?.checks?.length || 0} 项；目标包获准报告 {d.package_summary?.authorized_report_count ?? 0}、未获许可 {d.package_summary?.withheld_report_count ?? 0}；保密意见未进入目标包：{d.package_summary?.confidential_included === false ? '是（已确认）' : '—'}
          </div>
        </Card>
      )}

      {d.package && my === 'target_editor' && (
        <Card title="目标刊收到的材料包（已按同意范围裁剪）" extra={
          <span className="pill-row">
            <StatusPill label={d.package_summary.has_body ? '含正文' : '缺正文'} color={d.package_summary.has_body ? 'green' : 'orange'} />
            <StatusPill label={d.package_summary.has_identity ? '含身份' : '无身份'} color={d.package_summary.has_identity ? 'blue' : 'gray'} />
            <StatusPill label={`获准报告 ${d.package_summary.authorized_report_count}`} color="green" />
            <StatusPill label={`未获许可 ${d.package_summary.withheld_report_count}`} color="orange" />
          </span>}>
          {d.package_summary.has_body
            ? <div className="doc-text compact" style={{ maxHeight: 280 }}>{d.package.body}</div>
            : <Banner kind="warn">材料包缺正文（作者未同意转交正文，或正文为空）。</Banner>}
          <hr className="divider" />
          <FigureList figures={d.package.figures} compact />
          {d.package_summary.has_identity && (
            <><hr className="divider" /><div className="small"><strong>作者实名身份（仅目标编务）：</strong>
              {d.package.identity.real_name}（{d.package.identity.institution}）{d.package.identity.email ? ` · ${d.package.identity.email}` : ''}</div></>
          )}
        </Card>
      )}

      <Modal open={!!modal} title={modal?.title || ''} onClose={() => { setModal(null); setReason('') }}>
        <ReasonForm kind={modal?.kind || ''} onSubmit={(r) => {
          const k = modal?.kind
          setModal(null)
          if (!k) return
          dispatch(role, k, r, id, run, setNotice)
          setReason('')
        }} onCancel={() => setModal(null)} />
      </Modal>
    </div>
  )
}

function dispatch(role: string, kind: string, reason: string, id: number, run: any, setNotice: any) {
  const map: Record<string, [string, any, string]> = {
    cancel: ['POST', { reason }, `/transfer/${id}/cancel`],
    reject: ['POST', { reason }, `/transfer/${id}/target/reject`],
    close: ['POST', { reason, confirm: true }, `/transfer/${id}/source/close`],
    unfreeze: ['POST', { reason }, `/transfer/${id}/source/unfreeze`],
    resend: ['POST', { note: reason }, `/transfer/${id}/source/resend-receipt`],
  }
  const entry = map[kind]
  if (!entry) return
  const [method, body, path] = entry
  const fn = method === 'POST' ? post(path, body) : put(path, body)
  run(() => fn, '操作完成：' + kind).catch(() => setNotice({ kind: 'error', text: '操作失败' }))
}

function ReasonForm({ kind, onSubmit, onCancel }: { kind: string; onSubmit: (r: string) => void; onCancel: () => void }) {
  const [r, setR] = useState('')
  const label = { cancel: '中止转投原因', reject: '目标拒收原因', close: '原刊关闭说明', unfreeze: '解冻说明', resend: '重发回执说明' }[kind] || '说明'
  return (
    <>
      <label className="field"><span className="field-label">{label}</span>
        <textarea rows={3} value={r} onChange={(e) => setR(e.target.value)} autoFocus /></label>
      <div className="action-bar">
        <Button variant="secondary" onClick={onCancel}>取消</Button>
        <Button variant={kind === 'close' || kind === 'resend' || kind === 'unfreeze' ? 'primary' : 'danger'}
          onClick={() => onSubmit(r.trim())}>确认</Button>
      </div>
    </>
  )
}

function AuthorConsentEditor({ d, run, busy, setNotice }: { d: any; run: any; busy: boolean; setNotice: any }) {
  const [body, setBody] = useState(!!d.consents.body)
  const [identity, setIdentity] = useState(!!d.consents.identity)
  const [reports, setReports] = useState(!!d.consents.author_reports)
  const save = () => run(() => put(`/transfer/${d.id}/consents`, { body, identity, author_reports: reports }),
    '同意项已更新（仅起草阶段可改；提交后固定）')
  return (
    <div className="mt-12">
      <div className="radio-row">
        <label className="small"><input type="checkbox" style={{ width: 'auto' }} checked={body} onChange={(e) => setBody(e.target.checked)} /> 同意转交正文</label>
        <label className="small"><input type="checkbox" style={{ width: 'auto' }} checked={identity} onChange={(e) => setIdentity(e.target.checked)} /> 同意转交作者身份</label>
        <label className="small"><input type="checkbox" style={{ width: 'auto' }} checked={reports} onChange={(e) => setReports(e.target.checked)} /> 同意转交给作者的评审意见</label>
      </div>
      <div className="small muted">给编辑的保密意见固定不转（默认与强制均为不转）。评审报告另需原审稿人许可，作者同意不能替代。</div>
      <div className="action-bar"><Button size="sm" variant="secondary" disabled={busy} onClick={save}>保存同意项</Button></div>
    </div>
  )
}

function ReviewerConsentPanel({ d, run, busy }: { d: any; run: any; busy: boolean }) {
  return (
    <Card title="我的报告：向目标刊使用许可">
      {(d.report_consents || []).length === 0 && <Empty text="本次转投未涉及您的报告。" />}
      {(d.report_consents || []).map((c: any) => (
        <div key={c.id} className="opinion" style={{ marginBottom: 10 }}>
          <div className="opinion-head">
            <span className="alias">报告#{c.report_id}</span>
            <span className="small muted">目标刊：{c.target_journal_name}</span>
            {c.revoked_at ? <StatusPill label="已撤回许可" color="red" />
              : c.granted ? <StatusPill label="已许可" color="green" /> : <StatusPill label="待授权" color="orange" />}
          </div>
          <div className="opinion-body">
            {c.report && <div className="small muted">{c.report.public_summary}</div>}
            <div className="action-bar">
              {!c.granted && <Button size="sm" variant="success" disabled={busy}
                onClick={() => run(() => post(`/transfer/${d.id}/reports/${c.report_id}/consent`, { granted: true, reason: '同意向指定目标刊使用' }), '已许可向该目标刊使用本报告')}>同意向目标刊使用</Button>}
              {(c.granted || c.revoked_at) && !c.revoked_at && <Button size="sm" variant="danger" disabled={busy}
                onClick={() => run(() => post(`/transfer/${d.id}/reports/${c.report_id}/consent`, { granted: false, reason: '审稿人撤回许可' }), '已撤回许可；未获许可内容不再送出')}>撤回许可</Button>}
            </div>
          </div>
        </div>
      ))}
    </Card>
  )
}

function TargetPanel({ d, run, busy, modal, setModal }: { d: any; run: any; busy: boolean; modal: any; setModal: any }) {
  const [missing, setMissing] = useState<string[]>([])
  const [note, setNote] = useState('')
  const [validDays, setValidDays] = useState(7)
  const [terms, setTerms] = useState('')
  return (
    <Card title="目标刊办理（只读核查 → 条件接收承诺 → 激活）">
      <div className="action-bar">
        {d.can?.receive && <Button variant="primary" disabled={busy} onClick={() => run(() => post(`/transfer/${d.id}/target/receive`, {}), '已接收材料包并开始只读核查（非正式邀审）')}>接收材料包并开始核查</Button>}
        {d.can?.mark_duplicate && <Button variant="secondary" disabled={busy} onClick={() => run(() => post(`/transfer/${d.id}/target/receive`, { duplicate: true }), '已按重复包幂等处理，不重复建任务')}>收到重复包（幂等登记）</Button>}
        {d.can?.reject && <Button variant="danger" disabled={busy} onClick={() => setModal({ title: '目标刊拒收', kind: 'reject' })}>拒收</Button>}
        {d.can?.activate && <Button variant="success" disabled={busy} onClick={() => run(() => post(`/transfer/${d.id}/target/activate`, {}), '交接完成：目标激活并接手，生成新稿件号')}>核验回执 · 激活接手</Button>}
      </div>
      {d.can?.complete_check && (
        <div className="mt-12">
          <div className="field-label">材料核查（至少需 2 个模拟日；缺什么标什么，不伪装完整）</div>
          {(d.target_journal?.required_fields || []).map((f: string) => (
            <label key={f} className="small"><input type="checkbox" style={{ width: 'auto' }}
              checked={missing.includes(f)} onChange={(e) => setMissing(e.target.checked ? [...missing, f] : missing.filter((x) => x !== f))} /> 尚缺：{f}</label>
          ))}
          <input className="mt-8" placeholder="核查说明" value={note} onChange={(e) => setNote(e.target.value)} />
          <div className="action-bar">
            <Button size="sm" disabled={busy} onClick={() => run(() => post(`/transfer/${d.id}/target/complete-check`, { missing_fields: missing, note }), '核查完成，已标清材料缺口')}>提交核查结果</Button>
          </div>
        </div>
      )}
      {d.can?.commit && (
        <div className="mt-12">
          <div className="field-label">出有期限的条件接收承诺（非最终学术决定）</div>
          <div className="cal-controls">
            <label className="small">有效期(模拟天) <input type="number" style={{ width: 80 }} value={validDays} onChange={(e) => setValidDays(Number(e.target.value))} /></label>
          </div>
          <input className="mt-8" placeholder="承诺条款（如：沿用获准报告；原刊关闭回执送达后激活）" value={terms} onChange={(e) => setTerms(e.target.value)} />
          <div className="action-bar">
            <Button size="sm" variant="success" disabled={busy} onClick={() => run(() => post(`/transfer/${d.id}/target/commitment`, { valid_days: validDays, terms }), '已出条件接收承诺（有期限）')}>出条件接收承诺</Button>
          </div>
        </div>
      )}
      {d.status === 'active' && (
        <Banner kind="success">已激活：正式归属移至目标刊（{d.target_manuscript_code}）。可对获准报告逐份决定是否沿用。</Banner>
      )}
      {d.status === 'commitment' && <Banner kind="info">等待原刊确认关闭并送达回执；承诺到期未完成将失败。</Banner>}
      {d.status === 'awaiting_activation' && <Banner kind="info">原刊已关闭；核验关闭回执已送达后即可激活（回执丢失需原刊重发）。</Banner>}
      {d.report_consents?.filter((c: any) => c.granted && !c.revoked_at && c.report).length > 0 && (
        <div className="mt-12">
          <div className="field-label">沿用获准报告（保留原出处，禁止作为第二份独立意见）</div>
          {d.report_consents.filter((c: any) => c.granted && !c.revoked_at && c.report).map((c: any) => (
            <div key={c.id} className="point">
              <span className="point-content">报告#{c.report_id} {c.decision === 'adopted' ? <StatusPill label="已沿用" color="green" /> : c.decision === 'declined' ? <StatusPill label="不沿用" color="gray" /> : <StatusPill label="未决定" color="gray" />}</span>
              {!c.decision || c.decision === 'pending'
                ? <div className="table-actions">
                  <Button size="sm" variant="success" disabled={busy || !d.can?.adopt_reports} onClick={() => run(() => post(`/transfer/${d.id}/target/reports/${c.report_id}/adopt`, { adopt: true, note: '目标编辑核查后沿用' }), '已沿用获准报告')}>沿用</Button>
                  <Button size="sm" variant="secondary" disabled={busy || !d.can?.adopt_reports} onClick={() => run(() => post(`/transfer/${d.id}/target/reports/${c.report_id}/adopt`, { adopt: false, note: '目标编辑决定不沿用' }), '已不沿用')}>不沿用</Button>
                </div>
                : null}
            </div>
          ))}
        </div>
      )}
    </Card>
  )
}

function SourcePanel({ d, run, busy, setModal }: { d: any; run: any; busy: boolean; setModal: any }) {
  return (
    <Card title="原刊办理（确认关闭 / 明确解冻 / 重发回执）">
      <Banner kind="info">原刊冻结期间不开展新的正式审稿；原刊一经正式关闭不自动复活。冻结阶段拒收/撤销由原刊编辑明确解冻或按既有终结决定关闭，不由超时自动发出新的学术结论。</Banner>
      <div className="action-bar">
        {d.can?.confirm_closure && <Button variant="success" disabled={busy} onClick={() => setModal({ title: '原刊确认关闭并回执目标刊', kind: 'close' })}>确认关闭原刊（送达回执）</Button>}
        {d.can?.unfreeze && <Button variant="primary" disabled={busy} onClick={() => setModal({ title: '明确解冻原刊', kind: 'unfreeze' })}>明确解冻（恢复原办理）</Button>}
        {d.can?.resend_closure && <Button variant="secondary" disabled={busy} onClick={() => setModal({ title: '重发关闭回执', kind: 'resend' })}>重发关闭回执</Button>}
      </div>
    </Card>
  )
}

function AuthorPanel({ d, run, busy, setModal }: { d: any; run: any; busy: boolean; setModal: any }) {
  return (
    <Card title="作者办理">
      <div className="action-bar">
        {d.can?.submit && <Button variant="primary" disabled={busy} onClick={() => run(() => post(`/transfer/${d.id}/submit`, {}), '已提交：原刊进入转投冻结，目标收到材料包')}>提交转投（原刊转投冻结）</Button>}
        {d.can?.cancel && <Button variant="danger" disabled={busy} onClick={() => setModal({ title: '中止转投', kind: 'cancel' })}>中止转投</Button>}
      </div>
      {d.status === 'failed' && <Banner kind="warn">转投未成；若原刊已关闭，您可带走材料与拒收说明，另行新投。</Banner>}
    </Card>
  )
}
