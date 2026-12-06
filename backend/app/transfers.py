"""跨刊转投业务服务 —— 预接收（转投冻结）协议。

协议选择与理由（README 同步说明）：
  同一出版组内两刊交接采用 **预接收（转投冻结）**：
    作者起草并分别同意 → 原刊转投冻结（禁止新正式审稿）→ 目标刊只读核查
    （至少 TR_CHECK_DAYS 日）→ 目标刊出有期限的条件接收承诺 → 原刊确认关闭
    （回执）→ 目标激活并接手。
  相比“先关后送”，本协议在冻结期间保留了明确归属（原刊负责），
  交接前后不出现“无任何刊物在办”的空档；代价是目标多做一次未必被采用的预检、
  需要承诺期限与（拒收/撤销时）的取消协商。

关键不变量（服务层 + 数据库约束双重保证）：
  1. 同一作品（work_ref）至多一条未结束转投（部分唯一索引），
     故任一时刻至多一家刊物处于“可开展正式审稿”的在办状态；
  2. 原刊冻结/关闭期间，邀请、接受、交报告、开新轮、提建议、签决定一律 409；
  3. 给编辑的保密意见固定不转；实名身份、可发评审意见须作者逐项同意；
     评审报告另需原审稿人针对“指定目标刊”的单独许可，作者同意不能替代；
  4. 未获许可的报告内容不进入目标可见 DTO（不靠前端隐藏）；
  5. 原刊一经正式关闭不自动复活；冻结阶段拒收/撤销必须由原刊编辑明确解冻；
  6. 禁止转投回环：目标刊不得是该作品曾归属过的刊物；报告被沿用必须记出处。
"""
import json

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import clock as clock_mod
from app.constants import (
    CHECK_LABELS,
    CHECK_SOURCE_SCOPE,
    CHECK_TARGET_MATERIAL,
    DEC_ACCEPT,
    DEC_MAJOR,
    DEC_MINOR,
    DEC_REJECT,
    MS_ACCEPTED,
    MS_ANONYMITY_FIX,
    MS_REJECTED,
    MS_REVIEWING,
    MS_REVISION,
    MS_SUBMITTED,
    MS_TRANSFER_ACTIVE,
    MS_TRANSFER_CLOSED,
    MS_TRANSFER_FROZEN,
    MS_WITHDRAWN,
    RCPT_ACTIVATION,
    RCPT_CANCELLED,
    RCPT_CARRIED_AWAY,
    RCPT_COMMITMENT,
    RCPT_DUPLICATE_DELIVERY,
    RCPT_SOURCE_CLOSURE,
    RCPT_TARGET_RECEIVED,
    RCPT_TARGET_REJECTED,
    REL_RELEASED,
    ROLE_EDITOR,
    RND_CLOSED_WITHDRAWN,
    RND_DECIDED,
    RND_RECOMMENDED,
    RND_REPORTS_READY,
    RND_REVIEWING,
    RND_RECRUITING,
    RND_TRANSFER_FROZEN,
    SCOPE_AUTHOR_REPORTS,
    SCOPE_BODY,
    SCOPE_IDENTITY,
    TR_ACTIVE,
    TR_AWAITING_ACTIVATION,
    TR_CANCELLED,
    TR_CHECK_DAYS,
    TR_COMMITMENT,
    TR_COMMITMENT_VALID_DAYS,
    TR_DRAFT,
    TR_FAILED,
    TR_FROZEN,
    TR_OPEN_STATUSES,
    TR_TARGET_CHECKING,
)
from app.models import (
    Decision,
    Journal,
    Manuscript,
    ManuscriptVersion,
    ReviewAssignment,
    ReviewReport,
    ReviewRound,
    TransferCheckRecord,
    TransferImportedReport,
    TransferReceipt,
    TransferReportConsent,
    TransferRequest,
    User,
)
from app.serializers import loads_json


class TransferError(Exception):
    """转投业务错误（由 main.py 转成 {"detail": ...}，与 WorkflowError 同构）。"""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


def _now(db: Session) -> str:
    return clock_mod.to_iso(clock_mod.now(db))


def _event(db: Session, **kw):
    return clock_mod.add_event(db, **kw)


def _report_error(exc) -> TransferError:  # pragma: no cover - 便于统一异常文案
    return TransferError(f"转投办理失败：{exc}", 409)


# ---------------------------------------------------------------- 基础查询

def get_transfer_or_404(db: Session, transfer_id: int) -> TransferRequest:
    tr = db.get(TransferRequest, transfer_id)
    if tr is None:
        raise TransferError("转投办理不存在", 404)
    return tr


def get_journal(db: Session, journal_id: int) -> Journal:
    j = db.get(Journal, journal_id)
    if j is None:
        raise TransferError("刊物不存在", 404)
    return j


def journal_config(db: Session, journal_id: int) -> dict:
    j = db.get(Journal, journal_id)
    return loads_json(j.config_json, {}) if j else {}


def default_journal(db: Session) -> Journal:
    j = db.query(Journal).order_by(Journal.id).first()
    if j is None:
        raise TransferError("未配置任何刊物", 500)
    return j


def source_manuscript(db: Session, tr: TransferRequest) -> Manuscript:
    return db.get(Manuscript, tr.source_manuscript_id)


def source_round(db: Session, tr: TransferRequest) -> ReviewRound | None:
    return db.get(ReviewRound, tr.source_round_id) if tr.source_round_id else None


def scope_of(tr: TransferRequest) -> dict:
    return loads_json(tr.scope_json, {})


def missing_fields_of(tr: TransferRequest) -> list[str]:
    return loads_json(tr.missing_fields_json, [])


# ---------------------------------------------------------------- 角色与归属

def ensure_source_editor(db: Session, tr: TransferRequest, user: User) -> Manuscript:
    m = source_manuscript(db, tr)
    if user.role != ROLE_EDITOR:
        raise TransferError("仅责任编辑可办理原刊一侧的转投操作", 403)
    if m is None or m.responsible_editor_id != user.id:
        raise TransferError("您不是该稿件当前的责任编辑，无权办理（责任编辑可能已变更）", 403)
    return m


def ensure_target_editor(db: Session, tr: TransferRequest, user: User) -> Manuscript | None:
    if user.role != ROLE_EDITOR:
        raise TransferError("仅责任编辑可办理目标刊一侧的转投操作", 403)
    if user.journal_id != tr.target_journal_id:
        raise TransferError("您不属于目标刊编辑部，不能办理该转投", 403)
    return source_manuscript(db, tr)


def is_target_editor(db: Session, tr: TransferRequest, user: User) -> bool:
    return user.role == ROLE_EDITOR and user.journal_id == tr.target_journal_id


def is_source_editor(db: Session, tr: TransferRequest, user: User) -> bool:
    m = source_manuscript(db, tr)
    return user.role == ROLE_EDITOR and m is not None and m.responsible_editor_id == user.id


def is_author_of(db: Session, tr: TransferRequest, user: User) -> bool:
    m = source_manuscript(db, tr)
    return user.role == "author" and m is not None and m.author_id == user.id


# ---------------------------------------------------------------- 收据 / 核查

def add_receipt(db: Session, tr: TransferRequest, kind: str, *, from_journal_id=None,
                to_journal_id=None, delivery_state: str = "delivered", detail: str = "") -> TransferReceipt:
    seq = (db.query(TransferReceipt).filter(TransferReceipt.transfer_id == tr.id).count()) + 1
    r = TransferReceipt(
        transfer_id=tr.id, seq_no=seq, kind=kind,
        from_journal_id=from_journal_id if from_journal_id is not None else tr.source_journal_id,
        to_journal_id=to_journal_id if to_journal_id is not None else tr.target_journal_id,
        delivery_state=delivery_state, detail=detail, at=_now(db),
    )
    db.add(r)
    db.flush()
    return r


def _checks_of(db: Session, tr: TransferRequest, journal_id: int, kind: str) -> list[TransferCheckRecord]:
    return db.query(TransferCheckRecord).filter(
        TransferCheckRecord.transfer_id == tr.id,
        TransferCheckRecord.journal_id == journal_id,
        TransferCheckRecord.kind == kind,
    ).all()


def target_check_completed(db: Session, tr: TransferRequest) -> TransferCheckRecord | None:
    for c in _checks_of(db, tr, tr.target_journal_id, CHECK_TARGET_MATERIAL):
        if c.outcome == "completed":
            return c
    return None


def target_check_started(db: Session, tr: TransferRequest) -> TransferCheckRecord | None:
    rows = _checks_of(db, tr, tr.target_journal_id, CHECK_TARGET_MATERIAL)
    return rows[-1] if rows else None


def _release_pending_target_checks(db: Session, tr: TransferRequest) -> None:
    """作者中止/目标拒收时：目标已做核查保留为“未采用记录”，不宣称零成本。"""
    for c in _checks_of(db, tr, tr.target_journal_id, CHECK_TARGET_MATERIAL):
        if c.outcome in ("pending", "completed"):
            c.outcome = "retained_unused"


# ---------------------------------------------------------------- 稿件冻结 / 解冻

_SOURCE_EDITABLE_STATUSES = (MS_SUBMITTED, MS_ANONYMITY_FIX, MS_REVIEWING, MS_REVISION)


def _freeze_source(db: Session, tr: TransferRequest, m: Manuscript) -> None:
    if m.status in (MS_TRANSFER_FROZEN, MS_TRANSFER_CLOSED):
        return
    tr.source_prior_status = m.status
    m.status = MS_TRANSFER_FROZEN
    m.updated_at = _now(db)
    for rnd in m.rounds:
        if rnd.status not in (RND_DECIDED, RND_CLOSED_WITHDRAWN):
            rnd.status = RND_TRANSFER_FROZEN


def _restore_round_status(rnd: ReviewRound, db: Session) -> None:
    from app.models import EditorRecommendation
    if db.query(EditorRecommendation).filter(EditorRecommendation.round_id == rnd.id).first() is not None:
        rnd.status = RND_RECOMMENDED
        return
    formal = [a for a in rnd.assignments if a.status in ("accepted", "submitted")]
    valid = [r for r in rnd.reports if r.formal and r.kind == "original" and r.assignment
             and r.assignment.status == "submitted"]
    if len(valid) >= 2:
        rnd.status = RND_REPORTS_READY
    elif len(formal) >= 1:
        rnd.status = RND_REVIEWING
    else:
        rnd.status = RND_RECRUITING


def _unfreeze_source(db: Session, tr: TransferRequest, note: str = "") -> None:
    m = source_manuscript(db, tr)
    if m is None or m.status != MS_TRANSFER_FROZEN:
        tr.needs_source_action = False
        return
    m.status = tr.source_prior_status or MS_REVIEWING
    if m.status in (MS_TRANSFER_FROZEN, MS_TRANSFER_CLOSED):
        m.status = MS_REVIEWING
    m.updated_at = _now(db)
    for rnd in m.rounds:
        if rnd.status == RND_TRANSFER_FROZEN:
            _restore_round_status(rnd, db)
    tr.needs_source_action = False
    _event(db, type="transfer_unfreeze", title="原刊明确解冻，恢复原办理状态",
           detail=note or f"转投 {tr.id} 未成，原刊解除转投冻结并恢复既有状态（不自动发出新的学术结论）",
           manuscript_id=tr.source_manuscript_id, round_id=tr.source_round_id)


def _close_source(db: Session, tr: TransferRequest, m: Manuscript) -> None:
    m.status = MS_TRANSFER_CLOSED
    m.updated_at = _now(db)
    for rnd in m.rounds:
        if rnd.status not in (RND_DECIDED, RND_CLOSED_WITHDRAWN):
            rnd.status = RND_TRANSFER_FROZEN  # 保持冻结语义，不再开展正式审稿


# ---------------------------------------------------------------- 材料快照

def _source_version(db: Session, tr: TransferRequest) -> ManuscriptVersion | None:
    rnd = source_round(db, tr)
    if rnd:
        v = db.get(ManuscriptVersion, rnd.version_id)
        if v:
            return v
    m = source_manuscript(db, tr)
    if m and m.versions:
        return m.versions[-1]
    return None


def _released_author_reports(db: Session, tr: TransferRequest) -> list[ReviewReport]:
    rnd = source_round(db, tr)
    if rnd is None:
        return []
    return [r for r in rnd.reports
            if r.release_state == REL_RELEASED and r.formal and r.kind == "original"]


def _ensure_report_consent_records(db: Session, tr: TransferRequest) -> None:
    """为计划转交的可发报告建立“审稿人针对指定目标刊”的许可记录（默认待审，不授予）。"""
    if not (scope_of(tr).get(SCOPE_AUTHOR_REPORTS) and tr.consent_author_reports):
        return
    for r in _released_author_reports(db, tr):
        exists = db.query(TransferReportConsent).filter(
            TransferReportConsent.transfer_id == tr.id,
            TransferReportConsent.report_id == r.id,
        ).first()
        if exists is None:
            db.add(TransferReportConsent(
                transfer_id=tr.id, report_id=r.id, reviewer_id=r.reviewer_id,
                target_journal_id=tr.target_journal_id, granted=False, decision="pending",
            ))
    db.flush()


def _snapshot_materials(db: Session, tr: TransferRequest, m: Manuscript) -> None:
    v = _source_version(db, tr)
    scope = scope_of(tr)
    body = ""
    figures = "[]"
    if v is not None:
        body = v.content or ""
        figures = v.figures_json or "[]"
    else:
        body = m.current_content or ""
        figures = m.figures_json or "[]"
    tr.body_snapshot = body if scope.get(SCOPE_BODY, True) else ""
    tr.figures_snapshot = figures if scope.get(SCOPE_BODY, True) else "[]"
    if scope.get(SCOPE_IDENTITY) and tr.consent_identity:
        tr.identity_snapshot_json = json.dumps({
            "real_name": m.author_real_name,
            "institution": m.author_institution,
            "email": m.corresponding_email,
        }, ensure_ascii=False)
    else:
        tr.identity_snapshot_json = "{}"


def report_is_authorized(db: Session, tr: TransferRequest, report: ReviewReport) -> bool:
    """报告是否获准进入目标包：作者同意转交可发意见 + 原审稿人对指定目标刊单独许可。"""
    if not (scope_of(tr).get(SCOPE_AUTHOR_REPORTS) and tr.consent_author_reports):
        return False
    c = db.query(TransferReportConsent).filter(
        TransferReportConsent.transfer_id == tr.id,
        TransferReportConsent.report_id == report.id,
    ).first()
    if c is None:
        return False
    if c.revoked_at:
        return False
    return bool(c.granted) and c.target_journal_id == tr.target_journal_id


# ---------------------------------------------------------------- 字段缺口

def compute_missing_fields(db: Session, tr: TransferRequest, m: Manuscript, extra: list[str] | None = None) -> list[str]:
    """按目标刊配置比对必填字段；缺什么标什么，绝不伪装完整。"""
    cfg = journal_config(db, tr.target_journal_id)
    required = cfg.get("required_fields") or ["title", "body"]
    present: dict[str, bool] = {
        "title": bool(m.title.strip()),
        "abstract": bool(m.abstract.strip()),
        "body": bool(tr.body_snapshot.strip()),
        "figures": bool(loads_json(tr.figures_snapshot, [])),
        "identity": bool(loads_json(tr.identity_snapshot_json, {})),
        "author_reports": bool([r for r in _released_author_reports(db, tr) if report_is_authorized(db, tr, r)]),
    }
    missing = [f for f in required if not present.get(f, False)]
    if extra:
        for f in extra:
            if f and f not in missing:
                missing.append(f)
    return missing


# ---------------------------------------------------------------- 作者：起草 / 同意 / 提交 / 中止

_ALLOWED_SOURCE_STATUSES = (MS_SUBMITTED, MS_ANONYMITY_FIX, MS_REVIEWING)


def create_transfer(db: Session, m: Manuscript, user: User, payload) -> TransferRequest:
    if user.role != "author":
        raise TransferError("仅通讯作者可发起转投", 403)
    if m.author_id != user.id:
        raise TransferError("只能转投本人投稿的稿件", 403)
    if m.status in (MS_ACCEPTED, MS_REJECTED, MS_WITHDRAWN, MS_TRANSFER_CLOSED, MS_TRANSFER_ACTIVE):
        raise TransferError(f"稿件当前状态（{m.status}）不能发起转投", 409)
    if m.status not in _ALLOWED_SOURCE_STATUSES:
        raise TransferError("稿件当前状态不允许发起转投", 409)
    # 必须尚未发出终结决定
    if db.query(Decision).filter(Decision.manuscript_id == m.id).first() is not None:
        raise TransferError("该稿已发出终结决定，不能转投", 409)

    src_journal_id = m.journal_id or default_journal(db).id
    target = get_journal(db, payload.target_journal_id)
    if not target.is_active:
        raise TransferError("目标刊已停用", 409)
    if target.id == src_journal_id:
        raise TransferError("目标刊不能与原刊相同", 400)

    # 禁止转投回环：目标不得是该作品曾归属过/曾由之转出的刊物
    prior_journal_ids = {src_journal_id}
    if m.origin_journal_id:
        prior_journal_ids.add(m.origin_journal_id)
    for other in db.query(TransferRequest).filter(
        TransferRequest.work_ref == m.work_ref,
        TransferRequest.status.in_(TR_OPEN_STATUSES + (TR_CANCELLED, TR_FAILED)),
    ).all():
        prior_journal_ids.add(other.source_journal_id)
    if target.id in prior_journal_ids:
        raise TransferError("禁止转投回环：目标刊是该作品曾归属过的刊物，不能作为本次转投目标", 409)

    # 稿件类型必须由目标刊配置提供
    cfg = loads_json(target.config_json, {})
    types = cfg.get("manuscript_types") or []
    mtype = (payload.target_type or "").strip()
    if types and mtype and mtype not in types:
        raise TransferError(f"目标刊不接收该稿件类型（可用：{'、'.join(types)}）", 400)
    if types and not mtype:
        mtype = types[0]

    # 源轮次绑定
    rnd = None
    if payload.source_round_id:
        rnd = db.get(ReviewRound, payload.source_round_id)
        if rnd is None or rnd.manuscript_id != m.id:
            raise TransferError("源轮次不属于该稿件", 400)
    if rnd is None and m.rounds:
        rnd = m.rounds[-1]
    if rnd is None:
        raise TransferError("该稿尚无评审轮，无法绑定源轮次", 409)

    now = _now(db)
    scope = {
        SCOPE_BODY: bool(payload.scope_body),
        SCOPE_IDENTITY: bool(payload.scope_identity),
        SCOPE_AUTHOR_REPORTS: bool(payload.scope_author_reports),
    }
    tr = TransferRequest(
        protocol="pre_acceptance", status=TR_DRAFT,
        work_ref=m.work_ref or f"W-{m.id}",
        source_journal_id=src_journal_id, source_manuscript_id=m.id,
        source_round_id=rnd.id, source_editor_id=m.responsible_editor_id,
        source_prior_status=m.status,
        target_journal_id=target.id, target_manuscript_type=mtype,
        scope_json=json.dumps(scope, ensure_ascii=False),
        consent_body=bool(payload.scope_body), consent_body_at=now if payload.scope_body else None,
        consent_identity=bool(payload.scope_identity), consent_identity_at=now if payload.scope_identity else None,
        consent_author_reports=bool(payload.scope_author_reports),
        consent_author_reports_at=now if payload.scope_author_reports else None,
        request_note=payload.note or "",
        created_at=now, updated_at=now,
    )
    db.add(tr)
    try:
        db.flush()
    except IntegrityError:
        # 并发创建（作者在两个窗口同时发起/改目标）：部分唯一索引只放行一条
        db.rollback()
        raise TransferError("该作品已有未结束的转投办理（可能来自另一窗口），不能重复发起", 409)

    # 原刊范围核查记录（本次范围不符即转投的动因）
    db.add(TransferCheckRecord(
        transfer_id=tr.id, journal_id=src_journal_id, kind=CHECK_SOURCE_SCOPE,
        checked_by=m.responsible_editor_id,
        checked_by_name=(db.get(User, m.responsible_editor_id).display_name
                         if m.responsible_editor_id else ""),
        started_at=now, day_index=clock_mod.day_index(clock_mod.now(db)),
        outcome="completed", material_state="complete",
        note="责任编辑初审认为研究范围与拟投刊不符，尚未发出终结决定；经作者同意转同一出版组另一刊。",
    ))
    _snapshot_materials(db, tr, m)
    tr.missing_fields_json = json.dumps(compute_missing_fields(db, tr, m), ensure_ascii=False)
    _ensure_report_consent_records(db, tr)
    _event(db, type="transfer_create", title="作者发起跨刊转投（起草）",
           detail=(f"目标刊：{target.name}；材料范围：正文={scope[SCOPE_BODY]}、"
                   f"身份={scope[SCOPE_IDENTITY]}、可发评审意见={scope[SCOPE_AUTHOR_REPORTS]}；"
                   f"给编辑的保密意见默认不转。"),
           actor_id=user.id, actor_name=user.display_name, role=user.role,
           manuscript_id=m.id, round_id=tr.source_round_id)
    db.commit()
    db.refresh(tr)
    return tr


def update_consents(db: Session, tr: TransferRequest, user: User, payload) -> TransferRequest:
    m = source_manuscript(db, tr)
    if m is None or m.author_id != user.id:
        raise TransferError("只能办理本人稿件的转投", 403)
    if tr.status != TR_DRAFT:
        raise TransferError("仅在起草阶段可调整同意项；已提交冻结后目标刊与同意项固定", 409)
    now = _now(db)
    scope = scope_of(tr)
    if payload.body is not None:
        tr.consent_body = payload.body
        tr.consent_body_at = now if payload.body else None
        scope[SCOPE_BODY] = payload.body
    if payload.identity is not None:
        tr.consent_identity = payload.identity
        tr.consent_identity_at = now if payload.identity else None
        scope[SCOPE_IDENTITY] = payload.identity
    if payload.author_reports is not None:
        tr.consent_author_reports = payload.author_reports
        tr.consent_author_reports_at = now if payload.author_reports else None
        scope[SCOPE_AUTHOR_REPORTS] = payload.author_reports
    tr.scope_json = json.dumps(scope, ensure_ascii=False)
    tr.updated_at = now
    _snapshot_materials(db, tr, m)
    _ensure_report_consent_records(db, tr)
    tr.missing_fields_json = json.dumps(compute_missing_fields(db, tr, m), ensure_ascii=False)
    _event(db, type="transfer_consent", title="作者更新转投同意项",
           detail=f"正文={tr.consent_body}、身份={tr.consent_identity}、可发评审意见={tr.consent_author_reports}；"
                  "给编辑的保密意见固定不转。",
           actor_id=user.id, actor_name=user.display_name, role=user.role,
           manuscript_id=m.id, round_id=tr.source_round_id)
    db.commit()
    db.refresh(tr)
    return tr


def update_scope(db: Session, tr: TransferRequest, user: User, payload) -> TransferRequest:
    m = source_manuscript(db, tr)
    if m is None or m.author_id != user.id:
        raise TransferError("只能办理本人稿件的转投", 403)
    if tr.status != TR_DRAFT:
        raise TransferError("仅起草阶段可调整材料范围", 409)
    scope = scope_of(tr)
    if payload.scope_body is not None:
        scope[SCOPE_BODY] = payload.scope_body
        tr.consent_body = payload.scope_body
        tr.consent_body_at = _now(db) if payload.scope_body else None
    if payload.scope_identity is not None:
        scope[SCOPE_IDENTITY] = payload.scope_identity
        tr.consent_identity = payload.scope_identity
        tr.consent_identity_at = _now(db) if payload.scope_identity else None
    if payload.scope_author_reports is not None:
        scope[SCOPE_AUTHOR_REPORTS] = payload.scope_author_reports
        tr.consent_author_reports = payload.scope_author_reports
        tr.consent_author_reports_at = _now(db) if payload.scope_author_reports else None
    tr.scope_json = json.dumps(scope, ensure_ascii=False)
    tr.updated_at = _now(db)
    _snapshot_materials(db, tr, m)
    _ensure_report_consent_records(db, tr)
    tr.missing_fields_json = json.dumps(compute_missing_fields(db, tr, m), ensure_ascii=False)
    db.commit()
    db.refresh(tr)
    return tr


def submit_for_transfer(db: Session, tr: TransferRequest, user: User) -> TransferRequest:
    m = source_manuscript(db, tr)
    if m is None or m.author_id != user.id:
        raise TransferError("只能办理本人稿件的转投", 403)
    if tr.status != TR_DRAFT:
        raise TransferError("仅起草阶段可提交转投", 409)
    scope = scope_of(tr)
    if not tr.consent_body:
        raise TransferError("转投资料必须包含匿名正文，须作者明确同意正文转交", 400)
    if scope.get(SCOPE_IDENTITY) and not tr.consent_identity:
        raise TransferError("已选择转交作者身份，但未获得作者对身份转交的明确同意", 400)
    if scope.get(SCOPE_AUTHOR_REPORTS) and not tr.consent_author_reports:
        raise TransferError("已选择转交可发评审意见，但未获得作者对该项转交的同意", 400)

    now = _now(db)
    _snapshot_materials(db, tr, m)
    # 为计划转交的每份可发报告建立“审稿人针对指定目标刊”的许可记录（默认待审）
    _ensure_report_consent_records(db, tr)
    # 缺报告/未获许可说明（不伪装完整）
    unconsented = []
    for r in _released_author_reports(db, tr):
        if not report_is_authorized(db, tr, r):
            unconsented.append(f"报告#{r.id}")
    tr.report_scope_note = (
        "未转交报告：" + "、".join(unconsented) + "（尚待原审稿人对目标刊单独许可）"
        if unconsented else "计划转交的可发评审意见均已具备作者同意；审稿人许可见许可账本"
    )
    tr.missing_fields_json = json.dumps(
        compute_missing_fields(db, tr, m, extra=unconsented), ensure_ascii=False
    )
    tr.status = TR_FROZEN
    tr.frozen_at = now
    tr.source_editor_id = m.responsible_editor_id
    tr.updated_at = now
    _freeze_source(db, tr, m)
    _event(db, type="transfer_submit", title="作者提交转投，原刊进入转投冻结",
           detail=(f"源轮次 #{tr.source_round_id}；目标刊 {get_journal(db, tr.target_journal_id).name}；"
                   "原刊冻结期间禁止新的正式邀约/审稿/开轮/建议/决定；目标刊仅做只读材料核查。"),
           actor_id=user.id, actor_name=user.display_name, role=user.role,
           manuscript_id=m.id, round_id=tr.source_round_id)
    db.commit()
    db.refresh(tr)
    return tr


def cancel_transfer(db: Session, tr: TransferRequest, user: User, reason: str) -> TransferRequest:
    m = source_manuscript(db, tr)
    if m is None or m.author_id != user.id:
        raise TransferError("只能中止本人稿件的转投", 403)
    if tr.status not in (TR_DRAFT, TR_FROZEN, TR_TARGET_CHECKING, TR_COMMITMENT, TR_AWAITING_ACTIVATION):
        raise TransferError("当前状态不能中止转投", 409)
    if tr.source_closed_at:
        raise TransferError("原刊已正式关闭，不能中止；如目标拒收将另行出具可带走材料", 409)
    was_draft = tr.status == TR_DRAFT
    tr.status = TR_CANCELLED
    tr.cancelled_at = _now(db)
    tr.updated_at = _now(db)
    if not was_draft:
        _release_pending_target_checks(db, tr)
        tr.needs_source_action = True  # 由原刊编辑明确解冻
    add_receipt(db, tr, RCPT_CANCELLED, detail=reason or "作者中止转投")
    _event(db, type="transfer_cancel", title="作者中止跨刊转投",
           detail=(f"原因：{reason or '作者中止'}；目标刊已做核查保留为未采用记录（不宣称零成本）；"
                   "原刊需由责任编辑明确解冻，不由超时自动发出新的学术结论。") if not was_draft
                  else f"原因：{reason or '作者中止'}（起草阶段中止，未触发原刊冻结）",
           actor_id=user.id, actor_name=user.display_name, role=user.role,
           manuscript_id=m.id, round_id=tr.source_round_id)
    db.commit()
    db.refresh(tr)
    return tr


# ---------------------------------------------------------------- 审稿人：报告许可

def consents_for_reviewer(db: Session, reviewer: User) -> list[TransferReportConsent]:
    return db.query(TransferReportConsent).filter(
        TransferReportConsent.reviewer_id == reviewer.id,
    ).order_by(TransferReportConsent.id.desc()).all()


def set_report_consent(db: Session, tr: TransferRequest, report: ReviewReport, reviewer: User,
                       granted: bool, reason: str) -> TransferReportConsent:
    if report.reviewer_id != reviewer.id:
        raise TransferError("只能对本人提交的报告授权或撤回", 403)
    c = db.query(TransferReportConsent).filter(
        TransferReportConsent.transfer_id == tr.id,
        TransferReportConsent.report_id == report.id,
    ).first()
    if c is None or c.target_journal_id != tr.target_journal_id:
        raise TransferError("该报告未列入本次转投计划", 404)
    if tr.status in (TR_CANCELLED, TR_FAILED):
        raise TransferError("转投已结束，不能再变更报告许可", 409)
    now = _now(db)
    c.granted = bool(granted)
    if granted:
        c.granted_at = now
        c.revoked_at = None
        c.revoke_reason = ""
    else:
        c.revoked_at = now
        c.revoke_reason = reason or "审稿人撤回报告许可"
    c.target_journal_id = tr.target_journal_id
    db.commit()
    db.refresh(tr)
    # 许可变化后重算缺口与缺报告说明
    m = source_manuscript(db, tr)
    if m and tr.status in (TR_FROZEN, TR_TARGET_CHECKING, TR_COMMITMENT, TR_AWAITING_ACTIVATION):
        unconsented = [f"报告#{r.id}" for r in _released_author_reports(db, tr)
                       if not report_is_authorized(db, tr, r)]
        tr.missing_fields_json = json.dumps(
            compute_missing_fields(db, tr, m, extra=unconsented), ensure_ascii=False
        )
        db.commit()
        db.refresh(tr)
    target = get_journal(db, tr.target_journal_id)
    _event(db, type="transfer_report_consent",
           title="审稿人" + ("同意" if granted else "撤回") + "报告跨刊使用许可",
           detail=(f"报告#{report.id} 向 {target.name} 使用：" + ("已授权" if granted else f"已撤回（{reason}）；未获许可内容不得送出"))
                  + "（作者同意不能替代审稿人授权）",
           actor_id=reviewer.id, actor_name=reviewer.display_name, role=reviewer.role,
           manuscript_id=tr.source_manuscript_id, round_id=tr.source_round_id,
           commit=True)
    return c


# ---------------------------------------------------------------- 目标刊：接收 / 核查 / 承诺 / 拒收 / 激活

def target_receive(db: Session, tr: TransferRequest, user: User, duplicate: bool) -> TransferRequest:
    ensure_target_editor(db, tr, user)
    if tr.status in (TR_CANCELLED, TR_FAILED):
        raise TransferError("转投已结束，不能接收材料", 409)
    already = any(r.kind in (RCPT_TARGET_RECEIVED, RCPT_DUPLICATE_DELIVERY) for r in tr.receipts)
    if tr.status == TR_FROZEN and not already:
        tr.target_editor_id = user.id
        tr.status = TR_TARGET_CHECKING
        tr.updated_at = _now(db)
        now = _now(db)
        db.add(TransferCheckRecord(
            transfer_id=tr.id, journal_id=tr.target_journal_id, kind=CHECK_TARGET_MATERIAL,
            checked_by=user.id, checked_by_name=user.display_name,
            started_at=now, day_index=clock_mod.day_index(clock_mod.now(db)),
            outcome="pending", material_state="incomplete",
            note="目标刊只读材料核查开始（非正式邀审）；核查至少需 2 日。",
        ))
        add_receipt(db, tr, RCPT_TARGET_RECEIVED, detail=f"{get_journal(db, tr.target_journal_id).name} 编辑部接收材料包")
        _event(db, type="transfer_receive", title="目标刊接收转投材料包并开始只读核查",
               detail="目标收包不代表两刊都能继续正式审理；原刊仍处于转投冻结，目标仅做预检。",
               actor_id=user.id, actor_name=user.display_name, role=user.role,
               manuscript_id=tr.source_manuscript_id, round_id=tr.source_round_id)
        db.commit()
        db.refresh(tr)
        return tr
    # 重复包：幂等，仅记收据，不新建核查任务、不改状态
    if duplicate:
        add_receipt(db, tr, RCPT_DUPLICATE_DELIVERY,
                    detail="目标刊收到重复材料包，按幂等处理：不重复建任务、不重复计报告")
        _event(db, type="transfer_duplicate", title="目标刊收到重复材料包（幂等）",
               detail="未生成第二份核查任务或第二份报告；唯一在办状态不变。",
               actor_id=user.id, actor_name=user.display_name, role=user.role,
               manuscript_id=tr.source_manuscript_id, round_id=tr.source_round_id)
        db.commit()
        db.refresh(tr)
        return tr
    if tr.status == TR_TARGET_CHECKING or already:
        # 幂等：已接收
        return tr
    raise TransferError("当前状态不能接收材料包", 409)


def target_complete_check(db: Session, tr: TransferRequest, user: User, missing_fields: list[str], note: str) -> TransferRequest:
    ensure_target_editor(db, tr, user)
    if tr.status not in (TR_FROZEN, TR_TARGET_CHECKING):
        raise TransferError("当前状态不在目标核查阶段", 409)
    chk = target_check_started(db, tr)
    if chk is None or chk.outcome not in ("pending",):
        raise TransferError("尚未开始核查或核查已结束", 409)
    started = clock_mod.parse_iso(chk.started_at) if chk.started_at else clock_mod.now(db)
    elapsed = (clock_mod.now(db) - started).days
    if elapsed < TR_CHECK_DAYS:
        raise TransferError(f"目标材料核查至少需 {TR_CHECK_DAYS} 个模拟日，当前仅 {elapsed} 日，不能提前完成", 409)
    m = source_manuscript(db, tr)
    computed = compute_missing_fields(db, tr, m, extra=missing_fields)
    chk.outcome = "completed"
    chk.material_state = "complete" if not computed else "incomplete"
    chk.note = note or ("材料包完整" if not computed else "材料包尚缺：" + "、".join(computed))
    chk.day_index = clock_mod.day_index(clock_mod.now(db))
    tr.missing_fields_json = json.dumps(computed, ensure_ascii=False)
    tr.updated_at = _now(db)
    _event(db, type="transfer_check_complete", title="目标刊完成只读材料核查",
           detail=("材料完整，可决定是否沿用获准报告并出条件接收承诺。"
                   if not computed else f"材料尚有缺口：{'、'.join(computed)}；已标清尚缺而非伪装完整。"),
           actor_id=user.id, actor_name=user.display_name, role=user.role,
           manuscript_id=tr.source_manuscript_id, round_id=tr.source_round_id)
    db.commit()
    db.refresh(tr)
    return tr


def target_commitment(db: Session, tr: TransferRequest, user: User, valid_days: int, terms: str) -> TransferRequest:
    ensure_target_editor(db, tr, user)
    if tr.status != TR_TARGET_CHECKING:
        raise TransferError("须在目标核查完成并完成材料评估后才能出条件接收承诺", 409)
    if target_check_completed(db, tr) is None:
        raise TransferError("目标材料核查尚未完成，不能出条件接收承诺", 409)
    cfg = journal_config(db, tr.target_journal_id)
    rule = cfg.get("report_acceptance") or {}
    if rule.get("allow_partial", True) is False and missing_fields_of(tr):
        raise TransferError("目标刊报告接受规则要求材料完整，当前仍有缺口，不能出承诺", 409)
    days = valid_days or TR_COMMITMENT_VALID_DAYS
    now_dt = clock_mod.now(db)
    tr.status = TR_COMMITMENT
    tr.commitment_at = clock_mod.to_iso(now_dt)
    tr.commitment_deadline = clock_mod.to_iso(now_dt + clock_mod.timedelta(days=days))
    tr.commitment_terms = terms or ("条件接收：材料经目标刊编辑核查后沿用获准报告（原审稿人已同意的部分）；"
                                    "原刊正式关闭回执送达后激活。")
    tr.commitment_decided_by = user.id
    tr.updated_at = clock_mod.to_iso(now_dt)
    add_receipt(db, tr, RCPT_COMMITMENT,
                detail=f"目标刊条件接收承诺，有效期至 {tr.commitment_deadline[:10]}；是否沿用获准报告由目标编辑逐份决定")
    _event(db, type="transfer_commitment", title="目标刊出条件接收承诺（有期限）",
           detail=(f"承诺截止 {tr.commitment_deadline}；原刊确认关闭并送达回执后才激活目标；"
                   "承诺非最终学术决定，过期将失败并需原刊明确处理。"),
           actor_id=user.id, actor_name=user.display_name, role=user.role,
           manuscript_id=tr.source_manuscript_id, round_id=tr.source_round_id)
    db.commit()
    db.refresh(tr)
    return tr


def target_reject(db: Session, tr: TransferRequest, user: User, reason: str) -> TransferRequest:
    ensure_target_editor(db, tr, user)
    if tr.status not in (TR_FROZEN, TR_TARGET_CHECKING, TR_COMMITMENT, TR_AWAITING_ACTIVATION):
        raise TransferError("当前状态不能拒收", 409)
    now = _now(db)
    _release_pending_target_checks(db, tr)
    tr.status = TR_FAILED
    tr.failed_at = now
    tr.fail_reason = reason or "目标刊拒收"
    tr.updated_at = now
    add_receipt(db, tr, RCPT_TARGET_REJECTED, detail=tr.fail_reason)
    source_closed = bool(tr.source_closed_at)
    if source_closed:
        # 先关后被拒：原刊不复活；作者可带走材料与拒收说明，另行新投
        tr.needs_source_action = False
        add_receipt(db, tr, RCPT_CARRIED_AWAY, detail="原刊已关闭且目标拒收：作者可带走材料与拒收说明，另行新投")
        _event(db, type="transfer_reject", title="目标刊拒收（原刊已关闭）",
               detail=(f"原因：{tr.fail_reason}。原刊不自动复活；作者获得可带走的材料与拒收说明，"
                       "可另行新投，不能据此认定原刊已有新的学术结论。"),
               actor_id=user.id, actor_name=user.display_name, role=user.role,
               manuscript_id=tr.source_manuscript_id, round_id=tr.source_round_id)
    else:
        # 冻结阶段拒收：必须由原刊编辑明确解冻或按既有终结决定关闭
        tr.needs_source_action = True
        _event(db, type="transfer_reject", title="目标刊拒收（原刊仍在冻结）",
               detail=(f"原因：{tr.fail_reason}。原刊仍处转投冻结，须由责任编辑明确解冻或按既有终结决定关闭；"
                       "不由超时自动发出新的学术结论。"),
               actor_id=user.id, actor_name=user.display_name, role=user.role,
               manuscript_id=tr.source_manuscript_id, round_id=tr.source_round_id)
    db.commit()
    db.refresh(tr)
    return tr


def source_confirm_closure(db: Session, tr: TransferRequest, user: User, reason: str) -> TransferRequest:
    m = ensure_source_editor(db, tr, user)
    if tr.status != TR_COMMITMENT:
        raise TransferError("须由目标刊先出有条件接收承诺，原刊才可确认关闭", 409)
    if tr.commitment_deadline and tr.commitment_deadline < _now(db):
        raise TransferError("目标刊条件接收承诺已过期，不能关闭原刊", 409)
    now = _now(db)
    _close_source(db, tr, m)
    tr.source_closed_at = now
    tr.source_closed_by = user.id
    tr.status = TR_AWAITING_ACTIVATION
    tr.updated_at = now
    receipt = add_receipt(db, tr, RCPT_SOURCE_CLOSURE,
                          detail=reason or "原刊确认按转投正式关闭；目标收到回执后方可激活（原刊不自动复活）")
    _event(db, type="transfer_source_close", title="原刊正式关闭并回执目标刊",
           detail=(f"原刊稿件 {m.code} 已按转投关闭，不再开展正式审稿且不自动复活；"
                   f"关闭回执 #{receipt.id} 送达目标后，目标方可激活。"),
           actor_id=user.id, actor_name=user.display_name, role=user.role,
           manuscript_id=m.id, round_id=tr.source_round_id)
    db.commit()
    db.refresh(tr)
    return tr


def resend_closure_receipt(db: Session, tr: TransferRequest, user: User, note: str) -> TransferRequest:
    ensure_source_editor(db, tr, user)
    if not tr.source_closed_at:
        raise TransferError("原刊尚未关闭，无可重发的关闭回执", 409)
    r = add_receipt(db, tr, RCPT_SOURCE_CLOSURE, delivery_state="delivered",
                    detail=note or "原刊关闭回执重发（此前回执丢失，目标不能据此激活）")
    _event(db, type="transfer_receipt_resend", title="原刊重发转投关闭回执",
           detail=f"关闭回执 #{r.id} 已重发；目标再次送达后方可激活，避免回执丢失导致误激活。",
           actor_id=user.id, actor_name=user.display_name, role=user.role,
           manuscript_id=tr.source_manuscript_id, round_id=tr.source_round_id)
    db.commit()
    db.refresh(tr)
    return tr


def source_unfreeze(db: Session, tr: TransferRequest, user: User, note: str) -> TransferRequest:
    ensure_source_editor(db, tr, user)
    m = source_manuscript(db, tr)
    if m is None or m.status != MS_TRANSFER_FROZEN:
        raise TransferError("原刊当前不处于转投冻结，无需解冻", 409)
    _unfreeze_source(db, tr, note)
    tr.updated_at = _now(db)
    db.commit()
    db.refresh(tr)
    return tr


def _delivered_closure_receipt(tr: TransferRequest) -> TransferReceipt | None:
    for r in tr.receipts:
        if r.kind == RCPT_SOURCE_CLOSURE and r.delivery_state == "delivered":
            return r
    return None


def _next_target_code(db: Session, journal: Journal) -> str:
    prefix = journal.code_prefix
    used = db.query(Manuscript).filter(Manuscript.code.like(f"{prefix}-%")).count()
    return f"{prefix}-{used + 1:03d}"


def target_activate(db: Session, tr: TransferRequest, user: User) -> TransferRequest:
    ensure_target_editor(db, tr, user)
    if tr.status != TR_AWAITING_ACTIVATION:
        raise TransferError("原刊尚未关闭或已结束，不能激活目标", 409)
    if source_manuscript(db, tr).status != MS_TRANSFER_CLOSED:
        raise TransferError("原刊尚未正式关闭，不能激活目标", 409)
    if _delivered_closure_receipt(tr) is None:
        raise TransferError("原刊关闭回执未送达目标，不能激活；请原刊重发关闭回执", 409)
    if tr.commitment_deadline and tr.commitment_deadline < _now(db):
        raise TransferError("条件接收承诺已过期，不能激活目标", 409)
    if tr.target_manuscript_id:
        raise TransferError("目标稿件已生成，不能重复激活", 409)

    src = source_manuscript(db, tr)
    target = get_journal(db, tr.target_journal_id)
    now = _now(db)
    code = _next_target_code(db, target)
    tm = Manuscript(
        code=code, title=src.title, direction=src.direction, abstract=src.abstract,
        author_id=src.author_id, author_real_name=src.author_real_name,
        author_institution=src.author_institution, corresponding_email=src.corresponding_email,
        # 目标接案后为唯一在办刊物：进入“待匿名检查”，可走目标刊自己的正式评审流程；
        # 作品关联与原报告出处由 origin_* / work_ref 保留。
        status=MS_SUBMITTED, responsible_editor_id=user.id,
        journal_id=target.id, work_ref=src.work_ref or f"W-{src.id}",
        origin_code=src.code, origin_journal_id=src.journal_id, origin_transfer_id=tr.id,
        current_content=tr.body_snapshot, figures_json=tr.figures_snapshot or "[]",
        created_at=now, updated_at=now,
    )
    db.add(tm)
    db.flush()
    tr.target_manuscript_id = tm.id
    tr.target_manuscript_code = tm.code
    tr.target_editor_id = user.id
    tr.status = TR_ACTIVE
    tr.activated_at = now
    tr.updated_at = now
    add_receipt(db, tr, RCPT_ACTIVATION, detail=f"目标刊激活并接手，生成新稿件号 {tm.code}（保留作品关联与原报告出处）")
    _event(db, type="transfer_activate", title="交接完成：目标刊激活并接手",
           detail=(f"目标生成新稿件号 {tm.code}，作品关联 {tm.work_ref}，原报告出处保留；"
                   f"原刊 {src.code} 已关闭不复活。此后正式归属唯一在目标刊。"),
           actor_id=user.id, actor_name=user.display_name, role=user.role,
           manuscript_id=tm.id, round_id=tr.source_round_id)
    db.commit()
    db.refresh(tr)
    return tr


# ---------------------------------------------------------------- 目标刊：沿用获准报告

def adopt_report(db: Session, tr: TransferRequest, report: ReviewReport, user: User,
                 adopt: bool, note: str) -> TransferReportConsent:
    ensure_target_editor(db, tr, user)
    if tr.status != TR_ACTIVE or tr.target_manuscript_id is None:
        raise TransferError("交接完成、目标激活后才能沿用获准报告", 409)
    if report.round_id != tr.source_round_id:
        raise TransferError("该报告不属于本次转投的源轮次", 400)
    c = db.query(TransferReportConsent).filter(
        TransferReportConsent.transfer_id == tr.id,
        TransferReportConsent.report_id == report.id,
    ).first()
    if c is None:
        raise TransferError("该报告未列入本次转投", 404)
    if not report_is_authorized(db, tr, report):
        raise TransferError("该报告未同时具备作者同意与原审稿人对指定目标刊的许可，不能沿用", 403)
    now = _now(db)
    if adopt:
        exists = db.query(TransferImportedReport).filter(
            TransferImportedReport.transfer_id == tr.id,
            TransferImportedReport.source_report_id == report.id,
        ).first()
        if exists is None:
            alias = "审稿人 A" if (report.assignment and report.assignment.slot_no == 1) else (
                "审稿人 B" if (report.assignment and report.assignment.slot_no == 2) else "审稿人")
            db.add(TransferImportedReport(
                transfer_id=tr.id, source_report_id=report.id,
                target_manuscript_id=tr.target_manuscript_id, target_journal_id=tr.target_journal_id,
                provenance_label=(f"源自原刊报告#{report.id}（{alias}），原轮次 #{tr.source_round_id}；"
                                  "同一报告不作为目标刊独立第二意见"),
                imported_at=now,
            ))
        c.decision = "adopted"
        c.decision_note = note or "目标刊编辑核查后决定沿用该获准报告"
    else:
        c.decision = "declined"
        c.decision_note = note or "目标刊编辑决定不沿用该报告"
    c.decided_at = now
    _event(db, type="transfer_adopt_report",
           title="目标刊" + ("沿用" if adopt else "不沿用") + "获准报告",
           detail=(f"报告#{report.id}：" + ("已记入目标稿件并标注原报告出处，禁止作为第二份独立意见。" if adopt
                    else "目标编辑决定不沿用（原刊拒稿理由亦不作为目标刊决定）。")),
           actor_id=user.id, actor_name=user.display_name, role=user.role,
           manuscript_id=tr.target_manuscript_id, round_id=tr.source_round_id)
    db.commit()
    db.refresh(tr)
    return c


# ---------------------------------------------------------------- 超时清扫 / 演示工具

def sweep_transfer_expiries(db: Session, at_dt=None) -> int:
    """承诺过期 → 失败并保留原刊明确处理；不自动发出新的学术结论。"""
    at_dt = at_dt or clock_mod.now(db)
    at_iso = clock_mod.to_iso(at_dt)
    count = 0
    rows = db.query(TransferRequest).filter(
        TransferRequest.status.in_((TR_COMMITMENT, TR_TARGET_CHECKING)),
    ).all()
    for tr in rows:
        if tr.status == TR_COMMITMENT and tr.commitment_deadline and tr.commitment_deadline < at_iso:
            _release_pending_target_checks(db, tr)
            tr.status = TR_FAILED
            tr.failed_at = at_iso
            tr.fail_reason = "目标刊条件接收承诺过期"
            tr.needs_source_action = True
            tr.updated_at = at_iso
            add_receipt(db, tr, RCPT_TARGET_REJECTED,
                        detail="条件接收承诺过期，转投未成；原刊需明确解冻或按既有终结决定关闭")
            _event(db, type="transfer_expire", title="目标刊条件接收承诺过期",
                   detail=("承诺超期，转投失败；原刊仍处转投冻结，须由责任编辑明确解冻，"
                           "不由超时自动发出新的学术结论。"),
                   manuscript_id=tr.source_manuscript_id, round_id=tr.source_round_id)
            count += 1
    if count:
        db.commit()
    return count


def mark_closure_receipt_lost(db: Session, tr: TransferRequest) -> TransferReceipt | None:
    """演示/测试辅助：模拟“原刊关闭回执丢失”，目标因此不能激活。"""
    r = _delivered_closure_receipt(tr)
    if r is None:
        return None
    r.delivery_state = "lost"
    r.detail = (r.detail or "") + "（模拟回执丢失，目标不能据此激活）"
    db.commit()
    return r


# ---------------------------------------------------------------- 列表 / 范围

def transfers_for_author(db: Session, user: User) -> list[TransferRequest]:
    ids = [m.id for m in db.query(Manuscript).filter(Manuscript.author_id == user.id).all()]
    return (db.query(TransferRequest).filter(TransferRequest.source_manuscript_id.in_(ids))
            .order_by(TransferRequest.id.desc()).all()) if ids else []


def transfers_for_editor(db: Session, user: User) -> list[TransferRequest]:
    rows = db.query(TransferRequest).order_by(TransferRequest.id.desc()).all()
    out = []
    for tr in rows:
        if is_target_editor(db, tr, user) or is_source_editor(db, tr, user):
            out.append(tr)
    return out


def transfers_for_reviewer(db: Session, user: User) -> list[TransferRequest]:
    cids = {c.transfer_id for c in db.query(TransferReportConsent).filter(
        TransferReportConsent.reviewer_id == user.id).all()}
    if not cids:
        return []
    return db.query(TransferRequest).filter(TransferRequest.id.in_(cids)).order_by(TransferRequest.id.desc()).all()


def all_transfers(db: Session) -> list[TransferRequest]:
    return db.query(TransferRequest).order_by(TransferRequest.id.desc()).all()
