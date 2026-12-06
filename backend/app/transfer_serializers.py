"""跨刊转投 DTO（按角色与材料范围逐字段裁剪）。

安全要点（不靠前端隐藏）：
- 作者侧：只见本人稿件的转投，可发报告要点仅在“作者同意 + 原审稿人许可”时出现；
  实名身份与保密意见不出现在作者 DTO。
- 目标编辑侧：只见目标包内已获准内容；给编辑的保密意见固定不退；
  未获审稿人许可的报告不输出正文要点。
- 原编辑侧：可见原刊全部（含保密）——其本就对原稿有全量视角。
- 审稿人侧：只见与自己相关的许可与报告（本人报告）。
"""
from app.constants import (
    CHECK_LABELS,
    MS_STATUS_LABELS,
    RCPT_LABELS,
    SCOPE_AUTHOR_REPORTS,
    SCOPE_BODY,
    SCOPE_CONFIDENTIAL,
    SCOPE_IDENTITY,
    SCOPE_LABELS,
    TR_STATUS_LABELS,
)
from app.models import (
    Journal,
    Manuscript,
    ReviewReport,
    TransferCheckRecord,
    TransferReceipt,
    TransferReportConsent,
    TransferRequest,
    User,
)
from app.serializers import loads_json


def journal_public(j: Journal | None) -> dict | None:
    if j is None:
        return None
    cfg = loads_json(j.config_json, {})
    return {
        "id": j.id,
        "code": j.code,
        "name": j.name,
        "group_code": j.group_code,
        "code_prefix": j.code_prefix,
        "manuscript_types": cfg.get("manuscript_types", []),
        "required_fields": cfg.get("required_fields", []),
        "report_acceptance": cfg.get("report_acceptance", {}),
        "is_active": j.is_active,
    }


def _receipt_dict(r: TransferReceipt, db) -> dict:
    return {
        "id": r.id,
        "seq_no": r.seq_no,
        "kind": r.kind,
        "kind_label": RCPT_LABELS.get(r.kind, r.kind),
        "from_journal": (db.get(Journal, r.from_journal_id).name if r.from_journal_id and db.get(Journal, r.from_journal_id) else ""),
        "to_journal": (db.get(Journal, r.to_journal_id).name if r.to_journal_id and db.get(Journal, r.to_journal_id) else ""),
        "delivery_state": r.delivery_state,
        "detail": r.detail,
        "at": r.at,
    }


def _check_dict(c: TransferCheckRecord, db) -> dict:
    j = db.get(Journal, c.journal_id)
    return {
        "id": c.id,
        "journal_name": j.name if j else "",
        "kind": c.kind,
        "kind_label": CHECK_LABELS.get(c.kind, c.kind),
        "checked_by_name": c.checked_by_name,
        "started_at": c.started_at,
        "day_index": c.day_index,
        "outcome": c.outcome,
        "material_state": c.material_state,
        "note": c.note,
    }


def _report_brief(r: ReviewReport) -> dict:
    alias = "审稿人"
    if r.assignment and r.assignment.slot_no == 1:
        alias = "审稿人 A"
    elif r.assignment and r.assignment.slot_no == 2:
        alias = "审稿人 B"
    return {
        "id": r.id,
        "alias": alias,
        "submitted_at": r.submitted_at,
        "public_summary": r.public_summary,
        "points": [{"id": p.id, "code": p.code, "content": p.content}
                   for p in sorted(r.points, key=lambda p: p.sort_order)],
    }


def _consent_dict(c: TransferReportConsent, db, include_report: bool = False) -> dict:
    g = db.get(User, c.reviewer_id)
    out = {
        "id": c.id,
        "report_id": c.report_id,
        "reviewer_id": c.reviewer_id,
        "reviewer_name": g.display_name if g else "",
        "target_journal_id": c.target_journal_id,
        "granted": bool(c.granted) and not c.revoked_at,
        "granted_at": c.granted_at,
        "revoked_at": c.revoked_at,
        "revoke_reason": c.revoke_reason,
        "decision": c.decision,
        "decision_note": c.decision_note,
        "decided_at": c.decided_at,
    }
    if include_report:
        rep = db.get(ReviewReport, c.report_id)
        if rep:
            out["report"] = _report_brief(rep)
    return out


def _journal_name(db, jid) -> str:
    j = db.get(Journal, jid) if jid else None
    return j.name if j else ""


def _parse(dt_str: str):
    from datetime import datetime
    try:
        return datetime.fromisoformat(dt_str) if dt_str else None
    except ValueError:
        return None


def _timing_stats(db, tr: TransferRequest) -> dict:
    """统计“无任何刊物在办正式审稿”的时段，以及两刊已做的核查。

    预接收协议下：源刊冻结期间归属仍明确（原刊负责，只是暂停新正式审稿），
    真正“两刊皆不在办”的窗口 = 源刊关闭时刻 → 目标激活时刻（通常回执当日即激活，≈0 日）。
    """
    closed = _parse(tr.source_closed_at)
    activated = _parse(tr.activated_at)
    gap_days = 0
    if closed and activated and activated >= closed:
        gap_days = (activated - closed).days
    checks_by_journal: dict[str, int] = {}
    for c in tr.checks:
        j = db.get(Journal, c.journal_id)
        name = j.name if j else str(c.journal_id)
        checks_by_journal[name] = checks_by_journal.get(name, 0) + 1
    return {
        "no_active_window_days": gap_days,
        "no_active_window_note": (
            "源刊关闭→目标激活之间无任何刊物在办正式审稿（回执送达即激活，通常为 0 日）"
            if gap_days == 0 else
            f"源刊关闭→目标激活存在约 {gap_days} 日无在办正式审稿的窗口"
        ),
        "checks_done_total": len(tr.checks),
        "checks_by_journal": checks_by_journal,
        "frozen_days": (lambda f, c: (c - f).days if (f and c) else 0)(
            _parse(tr.frozen_at), _parse(tr.source_closed_at)),
    }


def transfer_base(db, tr: TransferRequest) -> dict:
    scope = loads_json(tr.scope_json, {})
    scope_items = []
    for key in (SCOPE_BODY, SCOPE_IDENTITY, SCOPE_AUTHOR_REPORTS, SCOPE_CONFIDENTIAL):
        if key == SCOPE_CONFIDENTIAL:
            scope_items.append({
                "key": key, "label": SCOPE_LABELS[key], "included": False,
                "consent_required": False, "note": "固定不转（默认与强制均为不转）",
            })
        else:
            consent_true = {
                SCOPE_BODY: tr.consent_body,
                SCOPE_IDENTITY: tr.consent_identity,
                SCOPE_AUTHOR_REPORTS: tr.consent_author_reports,
            }[key]
            scope_items.append({
                "key": key, "label": SCOPE_LABELS[key], "included": bool(scope.get(key)),
                "consent_required": True, "consent_given": bool(consent_true),
            })
    return {
        "id": tr.id,
        "protocol": tr.protocol,
        "protocol_label": "预接收（转投冻结）协议",
        "status": tr.status,
        "status_label": TR_STATUS_LABELS.get(tr.status, tr.status),
        "source_journal": journal_public(db.get(Journal, tr.source_journal_id)),
        "target_journal": journal_public(db.get(Journal, tr.target_journal_id)),
        "source_manuscript_id": tr.source_manuscript_id,
        "source_round_id": tr.source_round_id,
        "target_manuscript_type": tr.target_manuscript_type,
        "target_manuscript_code": tr.target_manuscript_code,
        "target_manuscript_id": tr.target_manuscript_id,
        "work_ref": tr.work_ref,
        "scope": scope_items,
        "consents": {
            "body": tr.consent_body, "body_at": tr.consent_body_at,
            "identity": tr.consent_identity, "identity_at": tr.consent_identity_at,
            "author_reports": tr.consent_author_reports, "author_reports_at": tr.consent_author_reports_at,
        },
        "confidential_not_transferred": True,
        "missing_fields": loads_json(tr.missing_fields_json, []),
        "report_scope_note": tr.report_scope_note,
        "commitment_at": tr.commitment_at,
        "commitment_deadline": tr.commitment_deadline,
        "commitment_terms": tr.commitment_terms,
        "expired": bool(tr.commitment_deadline and tr.status == "commitment"
                        and tr.commitment_deadline < db_current(db)),
        "source_closed_at": tr.source_closed_at,
        "frozen_at": tr.frozen_at,
        "activated_at": tr.activated_at,
        "cancelled_at": tr.cancelled_at,
        "failed_at": tr.failed_at,
        "fail_reason": tr.fail_reason,
        "needs_source_action": tr.needs_source_action,
        "request_note": tr.request_note,
        "duplicate_of_id": tr.duplicate_of_id,
        "timing": _timing_stats(db, tr),
        "created_at": tr.created_at,
        "updated_at": tr.updated_at,
    }


def db_current(db) -> str:
    from app import clock
    return clock.to_iso(clock.now(db))


def transfer_author_view(db, tr: TransferRequest) -> dict:
    """作者视角：不含实名快照与审稿人身份；报告要点仅在作者同意+审稿人许可时出现。"""
    out = transfer_base(db, tr)
    out["receipts"] = [_receipt_dict(r, db) for r in tr.receipts]
    out["checks"] = [_check_dict(c, db) for c in tr.checks]
    # 材料转交范围的简要自助说明与两刊状态、作者下一步
    author_consents = []
    for c in tr.report_consents:
        item = {
            # 作者视角不得出现审稿人真实姓名/ID
            "id": c.id,
            "report_id": c.report_id,
            "granted": bool(c.granted) and not c.revoked_at,
            "granted_at": c.granted_at,
            "revoked_at": c.revoked_at,
            "revoke_reason": c.revoke_reason,
            "decision": c.decision,
            "decision_note": c.decision_note,
            "decided_at": c.decided_at,
            "report": (_report_brief(db.get(ReviewReport, c.report_id))
                       if (c.granted and not c.revoked_at and tr.consent_author_reports)
                       else None),
        }
        author_consents.append(item)
    out["report_consents"] = author_consents
    out["can"] = _author_capabilities(tr)
    out["next_steps"] = _author_next_steps(db, tr)
    return out


def _author_capabilities(tr: TransferRequest) -> dict:
    return {
        "edit_consents": tr.status == "draft",
        "submit": tr.status == "draft" and tr.consent_body,
        "cancel": tr.status in ("draft", "frozen", "target_checking", "commitment", "awaiting_activation")
        and not tr.source_closed_at,
    }


def _author_next_steps(db, tr: TransferRequest) -> list[str]:
    s = tr.status
    if s == "draft":
        return ["分别勾选同意：正文、作者身份、给作者的评审意见（保密意见不转）",
                "为计划转交的评审意见取得原审稿人许可（作者同意不能替代）",
                "确认目标刊与稿件类型后提交；提交将令原刊进入转投冻结"]
    if s == "frozen":
        return ["等待目标刊编辑部接收材料包并开始只读核查（至少 2 日）",
                "可在此期间撤回对报告的许可 / 中止转投（目标核查保留为未采用记录）"]
    if s == "target_checking":
        return ["等待目标刊完成材料核查；缺口以书面形式返回，不伪装完整"]
    if s == "commitment":
        return [f"目标刊已出条件接收承诺（截止 {tr.commitment_deadline}）；等待原刊确认关闭并送达回执",
                "承诺过期将失败；失败后原刊由编辑明确解冻或按既有决定关闭"]
    if s == "awaiting_activation":
        return ["原刊已关闭；等待目标刊收到关闭回执后激活（回执丢失需原刊重发）"]
    if s == "active":
        return ["交接完成：正式归属已移至目标刊；可在目标稿查看沿用报告的原出处"]
    if s == "cancelled":
        return ["已中止；目标已做核查保留为未采用记录（非零成本）；原刊由编辑明确解冻"]
    if s == "failed":
        return ["转投未成：" + (tr.fail_reason or "见收据"),
                "原刊已关闭时：可带走材料与拒收说明，另行新投；原刊在冻结时：等待编辑解冻或按既有决定关闭"]
    return []


def transfer_source_editor_view(db, tr: TransferRequest) -> dict:
    out = transfer_base(db, tr)
    out["receipts"] = [_receipt_dict(r, db) for r in tr.receipts]
    out["checks"] = [_check_dict(c, db) for c in tr.checks]
    out["report_consents"] = [_consent_dict(c, db, include_report=True) for c in tr.report_consents]
    # 原编辑可见原稿全部（含保密）；这里提供报告许可与保密不外送确认
    out["confidential_present_in_package"] = False
    out["can"] = _source_capabilities(tr)
    return out


def _source_capabilities(tr: TransferRequest) -> dict:
    return {
        "confirm_closure": tr.status == "commitment" and not tr.source_closed_at,
        "unfreeze": tr.needs_source_action,
        "resend_closure": bool(tr.source_closed_at) and tr.status == "awaiting_activation",
    }


def transfer_target_view(db, tr: TransferRequest) -> dict:
    out = transfer_base(db, tr)
    out["receipts"] = [_receipt_dict(r, db) for r in tr.receipts]
    out["checks"] = [_check_dict(c, db) for c in tr.checks]
    body = tr.body_snapshot or ""
    figs = loads_json(tr.figures_snapshot, [])
    identity = loads_json(tr.identity_snapshot_json, {})
    # 报告：仅输出“作者同意 + 审稿人许可”的获准报告要点；未获许可者只给占位
    consents_out = []
    for c in tr.report_consents:
        rep = db.get(ReviewReport, c.report_id)
        authorized = bool(c.granted and not c.revoked_at and tr.consent_author_reports)
        item = _consent_dict(c, db, include_report=False)
        if authorized and rep is not None:
            item["report"] = _report_brief(rep)
        else:
            item["report"] = None
            item["withheld_reason"] = ("未获原审稿人对目标刊的许可，报告内容不转交"
                                       if not (c.granted and not c.revoked_at)
                                       else "作者未同意转交评审意见")
        consents_out.append(item)
    out["report_consents"] = consents_out
    out["package"] = {
        "body": body,                      # 已按正文同意裁剪
        "figures": figs,
        "identity": identity,              # 已按身份同意裁剪（未同意=空）
    }
    has_body = bool(body.strip())
    released = [c for c in tr.report_consents if c.granted and not c.revoked_at and tr.consent_author_reports]
    out["package_summary"] = {
        "has_body": has_body,
        "has_identity": bool(identity),
        "authorized_report_count": len(released),
        "withheld_report_count": sum(1 for c in tr.report_consents if not (c.granted and not c.revoked_at)),
        "confidential_included": False,
        "complete": not loads_json(tr.missing_fields_json, []),
    }
    out["target_config"] = journal_public(db.get(Journal, tr.target_journal_id))
    out["can"] = _target_capabilities(db, tr)
    out["next_steps"] = _target_next_steps(db, tr)
    return out


def _target_capabilities(db, tr: TransferRequest) -> dict:
    from app.transfers import target_check_completed
    return {
        "receive": tr.status == "frozen",
        "mark_duplicate": tr.status in ("frozen", "target_checking", "commitment", "awaiting_activation"),
        "complete_check": tr.status in ("frozen", "target_checking") and not target_check_completed(db, tr),
        "commit": tr.status == "target_checking" and target_check_completed(db, tr) is not None,
        "reject": tr.status in ("frozen", "target_checking", "commitment", "awaiting_activation"),
        "activate": tr.status == "awaiting_activation",
        "adopt_reports": tr.status == "active",
    }


def _target_next_steps(db, tr: TransferRequest) -> list[str]:
    from app.transfers import target_check_completed
    s = tr.status
    if s == "frozen":
        return ["接收材料包并开始只读核查（非正式邀审）"]
    if s == "target_checking":
        if target_check_completed(db, tr) is None:
            return ["完成材料核查（最早核查满 2 日后），标出尚缺字段，不伪装完整"]
        return ["核查完成：逐份决定是否沿用获准报告，并出有期限的条件接收承诺"]
    if s == "commitment":
        return ["等待原刊确认关闭并送达回执；承诺到期未完成将失败"]
    if s == "awaiting_activation":
        return ["核验原刊关闭回执已送达后激活并接案；回执丢失需原刊重发"]
    if s == "active":
        return ["交接完成：按目标刊正式流程开展审稿；沿用报告须保留原出处，不作为第二份独立意见"]
    return []


def transfer_reviewer_view(db, tr: TransferRequest, reviewer: User) -> dict:
    out = transfer_base(db, tr)
    mine = [c for c in tr.report_consents if c.reviewer_id == reviewer.id]
    out["report_consents"] = [
        {**_consent_dict(c, db, include_report=True),
         "target_journal_name": _journal_name(db, c.target_journal_id)}
        for c in mine
    ]
    out["target_journal_name"] = _journal_name(db, tr.target_journal_id)
    out["receipts"] = [_receipt_dict(r, db) for r in tr.receipts]  # 审稿人可见许可相关收据（不含保密）
    return out


def transfer_editor_view(db, tr: TransferRequest, user: User) -> dict:
    """编辑通用视图：按归属自动选择源/目标视图，并标注本人角色。"""
    from app.transfers import is_source_editor, is_target_editor
    as_source = is_source_editor(db, tr, user)
    as_target = is_target_editor(db, tr, user)
    if as_target and not as_source:
        view = transfer_target_view(db, tr)
        view["my_role"] = "target_editor"
        return view
    if as_source and not as_target:
        view = transfer_source_editor_view(db, tr)
        view["my_role"] = "source_editor"
        return view
    # 既非源也非目标：不应出现（路由层会过滤），返回最小安全视图
    view = transfer_base(db, tr)
    view["my_role"] = "none"
    return view


def transfer_chief_view(db, tr: TransferRequest) -> dict:
    """主编总览：编务领导视角，可并列看到源/目标两侧（保密意见仍不进入“目标包”字段）。"""
    out = transfer_target_view(db, tr)
    out["my_role"] = "chief"
    out["source_editor_view"] = {
        "receipts": [_receipt_dict(r, db) for r in tr.receipts],
        "checks": [_check_dict(c, db) for c in tr.checks],
        "report_consents": [_consent_dict(c, db, include_report=True) for c in tr.report_consents],
        "confidential_present_in_package": False,
        "can": _source_capabilities(tr),
    }
    return out


def journal_list_item(db, j: Journal) -> dict:
    return journal_public(j)
