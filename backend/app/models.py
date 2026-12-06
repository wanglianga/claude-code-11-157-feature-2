"""ORM 模型。

关键不变量在数据库层与服务层双重保证：
- 每轮恰好两个正式席位：(round_id, slot_no) 对“已接受/已提交”任务建部分唯一索引；
- 同一轮同一审稿人只有一条邀约记录（防重复接受形成第三任务）；
- 稿件版本、评审报告均为只增不改的快照；补充意见、准备稿修改另留记录；
- 给编辑的保密栏与可发作者栏是不同列，作者侧序列化器从不读取保密列。
- 跨刊转投：同一作品（work_ref）至多一条“未结束”转投，由部分唯一索引兜底，
  确保任一时刻至多一家刊物处于可开展正式审稿的在办状态。
"""
from sqlalchemy import (
    Boolean,
    Column,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import relationship

from app.database import Base


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    username = Column(String(64), unique=True, nullable=False, index=True)
    password_hash = Column(String(256), nullable=False)
    role = Column(String(16), nullable=False, index=True)   # author/editor/reviewer/chief
    display_name = Column(String(64), nullable=False)
    institution = Column(String(128), nullable=False, default="")
    title = Column(String(64), default="")
    # 所属刊（编辑/主编按刊分权；作者/审稿人可为空）
    journal_id = Column(Integer, ForeignKey("journals.id"), nullable=True, index=True)
    # 审稿人专业方向（JSON 数组字符串），如 ["信息可视化","图表设计"]
    expertise = Column(Text, default="[]")
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(String(32), nullable=False)


class SessionToken(Base):
    __tablename__ = "sessions"

    token = Column(String(64), primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    created_at = Column(String(32), nullable=False)


class SimState(Base):
    __tablename__ = "sim_state"

    id = Column(Integer, primary_key=True)  # 固定单行 id=1
    current_at = Column(String(32), nullable=False)


class TimelineEvent(Base):
    __tablename__ = "timeline_events"

    id = Column(Integer, primary_key=True)
    at = Column(String(32), nullable=False, index=True)
    day_index = Column(Integer, nullable=False, default=1)
    type = Column(String(32), nullable=False)
    title = Column(String(256), nullable=False)
    detail = Column(Text, default="")
    actor_id = Column(Integer, nullable=True)
    actor_name = Column(String(64), default="")
    role = Column(String(16), default="")
    manuscript_id = Column(Integer, nullable=True, index=True)
    round_id = Column(Integer, nullable=True, index=True)


class Manuscript(Base):
    __tablename__ = "manuscripts"

    id = Column(Integer, primary_key=True)
    code = Column(String(32), unique=True, nullable=False, index=True)   # 如 J2026-001
    title = Column(String(256), nullable=False)
    direction = Column(String(128), nullable=False)                     # 研究方向
    abstract = Column(Text, default="")
    # 作者实名与机构（仅编辑/主编可见；绝不进入审稿人或作者对外 DTO 的审稿侧）
    author_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    author_real_name = Column(String(64), nullable=False)
    author_institution = Column(String(128), nullable=False)
    corresponding_email = Column(String(128), default="")

    status = Column(String(32), nullable=False, default="submitted", index=True)
    # 责任编辑（实时权限判断一律以此列为准；换人后旧编辑立即失权）
    responsible_editor_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)

    # —— 跨刊转投出处与归属 ——
    # 稿件当前归属刊物（NULL=历史样例兼容，视同默认刊）；转投激活后改为目标刊
    journal_id = Column(Integer, ForeignKey("journals.id"), nullable=True, index=True)
    # 作品关联键：同一原创稿件跨刊共享同一 work_ref，用来禁止“回环”“同一报告算两份”
    work_ref = Column(String(64), nullable=False, default="", index=True)
    # 转投生成的稿件保留出处：源刊稿件号与源刊 id（首次投递为空）
    origin_code = Column(String(32), default="")
    origin_journal_id = Column(Integer, ForeignKey("journals.id"), nullable=True)
    origin_transfer_id = Column(Integer, nullable=True)  # 产生本稿的转投记录 id

    # 投稿时的匿名正文（匿名补正阶段可修改；首轮开轮时快照为不可变版本）
    current_content = Column(Text, nullable=False, default="")
    figures_json = Column(Text, nullable=False, default="[]")           # 图表清单 JSON
    anonymity_findings = Column(Text, default="")                       # 最近一次匿名检查发现（JSON）
    anonymity_checked_at = Column(String(32), nullable=True)

    withdraw_reason = Column(Text, default="")
    withdrawn_at = Column(String(32), nullable=True)
    created_at = Column(String(32), nullable=False)
    updated_at = Column(String(32), nullable=False)

    versions = relationship("ManuscriptVersion", back_populates="manuscript", order_by="ManuscriptVersion.version_no")
    rounds = relationship("ReviewRound", back_populates="manuscript", order_by="ReviewRound.seq")


class EditorAssignmentLog(Base):
    __tablename__ = "editor_assignment_logs"

    id = Column(Integer, primary_key=True)
    manuscript_id = Column(Integer, ForeignKey("manuscripts.id"), nullable=False, index=True)
    editor_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    action = Column(String(16), nullable=False)   # assigned / reassigned
    actor_id = Column(Integer, nullable=True)
    note = Column(Text, default="")
    at = Column(String(32), nullable=False)


class RecusalEntry(Base):
    """作者申报的回避表：可关联到具体审稿账号，也可只登记姓名/机构。"""
    __tablename__ = "recusal_entries"

    id = Column(Integer, primary_key=True)
    manuscript_id = Column(Integer, ForeignKey("manuscripts.id"), nullable=False, index=True)
    reviewer_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    name = Column(String(64), nullable=False)
    institution = Column(String(128), default="")
    reason = Column(Text, default="")


class ContentEditLog(Base):
    """匿名补正等正文修改留痕（每次保存一份快照）。"""
    __tablename__ = "content_edit_logs"

    id = Column(Integer, primary_key=True)
    manuscript_id = Column(Integer, ForeignKey("manuscripts.id"), nullable=False, index=True)
    actor_id = Column(Integer, nullable=False)
    kind = Column(String(32), nullable=False)     # anonymity_fix / revision
    note = Column(Text, default="")
    content_snapshot = Column(Text, nullable=False)
    at = Column(String(32), nullable=False)


class ManuscriptVersion(Base):
    """不可变正文版本：首轮匿名稿 V1、返修新稿 V2…… 轮次绑定且报告引用此版本。"""
    __tablename__ = "manuscript_versions"

    id = Column(Integer, primary_key=True)
    manuscript_id = Column(Integer, ForeignKey("manuscripts.id"), nullable=False, index=True)
    version_no = Column(Integer, nullable=False)
    label = Column(String(64), nullable=False)
    content = Column(Text, nullable=False)
    figures_json = Column(Text, nullable=False, default="[]")
    change_summary = Column(Text, default="")
    created_by_id = Column(Integer, nullable=False)
    created_at = Column(String(32), nullable=False)

    manuscript = relationship("Manuscript", back_populates="versions")

    __table_args__ = (
        UniqueConstraint("manuscript_id", "version_no", name="uq_version_no"),
    )


class ReviewRound(Base):
    __tablename__ = "review_rounds"

    id = Column(Integer, primary_key=True)
    manuscript_id = Column(Integer, ForeignKey("manuscripts.id"), nullable=False, index=True)
    seq = Column(Integer, nullable=False)                    # 第 1 轮、第 2 轮……
    version_id = Column(Integer, ForeignKey("manuscript_versions.id"), nullable=False)
    status = Column(String(32), nullable=False, default="recruiting")
    anonymity_passed = Column(Boolean, default=False, nullable=False)
    created_at = Column(String(32), nullable=False)
    closed_at = Column(String(32), nullable=True)

    manuscript = relationship("Manuscript", back_populates="rounds")
    assignments = relationship("ReviewAssignment", back_populates="round", order_by="ReviewAssignment.id")
    reports = relationship("ReviewReport", back_populates="round")

    __table_args__ = (
        UniqueConstraint("manuscript_id", "seq", name="uq_round_seq"),
    )


class ReviewAssignment(Base):
    """邀约 + 评审任务合一。状态为 accepted/submitted 的行占据正式席位。"""
    __tablename__ = "review_assignments"

    id = Column(Integer, primary_key=True)
    round_id = Column(Integer, ForeignKey("review_rounds.id"), nullable=False, index=True)
    reviewer_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    slot_no = Column(Integer, nullable=True)                 # 1 / 2，接受时原子分配
    status = Column(String(24), nullable=False, default="pending", index=True)

    invited_at = Column(String(32), nullable=False)
    deadline_at = Column(String(32), nullable=False)
    responded_at = Column(String(32), nullable=True)
    accepted_at = Column(String(32), nullable=True)
    submitted_at = Column(String(32), nullable=True)
    closed_at = Column(String(32), nullable=True)
    withdraw_by = Column(String(16), default="")            # editor/reviewer/system/author_withdrawal
    reason = Column(Text, default="")
    invitation_note = Column(Text, default="")

    round = relationship("ReviewRound", back_populates="assignments")
    report = relationship("ReviewReport", back_populates="assignment", uselist=False)

    __table_args__ = (
        UniqueConstraint("round_id", "reviewer_id", name="uq_round_reviewer"),
        # 正式席位部分唯一索引：同一轮同一席号至多一个 accepted/submitted 任务
        Index(
            "uq_round_slot",
            "round_id",
            "slot_no",
            unique=True,
            sqlite_where=text("status IN ('accepted','submitted')"),
        ),
    )


class ReviewReport(Base):
    """审稿报告原件：提交后不覆写。保密列与可发列物理分离。"""
    __tablename__ = "review_reports"

    id = Column(Integer, primary_key=True)
    assignment_id = Column(Integer, ForeignKey("review_assignments.id"), nullable=False, unique=True)
    round_id = Column(Integer, ForeignKey("review_rounds.id"), nullable=False, index=True)
    version_id = Column(Integer, ForeignKey("manuscript_versions.id"), nullable=False)  # 对原稿的引用
    reviewer_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)

    kind = Column(String(16), nullable=False, default="original")  # original / late（退出后晚交）
    formal = Column(Boolean, nullable=False, default=True)          # 是否计入本轮两份有效报告
    # —— 保密栏：仅责任编辑/主编可见，任何作者接口都不得序列化 ——
    confidential_note = Column(Text, default="")
    reviewer_recommendation = Column(String(24), default="")       # 审稿人个人倾向（编辑参考，不自动定案）
    editor_review_note = Column(Text, default="")                  # 编辑审看备注（保密）
    # —— 可发作者栏：经编辑审看开放后，作者可见 ——
    public_summary = Column(Text, default="")

    release_state = Column(String(16), nullable=False, default="unreleased", index=True)
    released_at = Column(String(32), nullable=True)

    invalidated_reason = Column(Text, default="")
    invalidated_at = Column(String(32), nullable=True)
    late_attribution = Column(Text, default="")                    # 晚交归属说明

    submitted_at = Column(String(32), nullable=False)

    assignment = relationship("ReviewAssignment", back_populates="report")
    round = relationship("ReviewRound", back_populates="reports")
    points = relationship("ReviewPoint", back_populates="report", order_by="ReviewPoint.sort_order")
    supplements = relationship("ReportSupplement", back_populates="report", order_by="ReportSupplement.id")


class ReviewPoint(Base):
    """报告中的逐条意见（稳定编号，供作者逐条回应）。"""
    __tablename__ = "review_points"

    id = Column(Integer, primary_key=True)
    report_id = Column(Integer, ForeignKey("review_reports.id"), nullable=False, index=True)
    code = Column(String(16), nullable=False)          # P1 / P2 ...
    content = Column(Text, nullable=False)
    sort_order = Column(Integer, nullable=False, default=0)

    report = relationship("ReviewReport", back_populates="points")


class ReportSupplement(Base):
    """补充意见：另留记录，不覆写原报告；同样分保密/可发两栏并单独审看发放。"""
    __tablename__ = "report_supplements"

    id = Column(Integer, primary_key=True)
    report_id = Column(Integer, ForeignKey("review_reports.id"), nullable=False, index=True)
    public_text = Column(Text, default="")
    confidential_note = Column(Text, default="")
    release_state = Column(String(16), nullable=False, default="unreleased")
    released_at = Column(String(32), nullable=True)
    created_at = Column(String(32), nullable=False)

    report = relationship("ReviewReport", back_populates="supplements")


class EditorRecommendation(Base):
    """责任编辑在两份有效报告齐备后提出的接收/返修/拒稿建议（主编确认前不发决定）。"""
    __tablename__ = "editor_recommendations"

    id = Column(Integer, primary_key=True)
    round_id = Column(Integer, ForeignKey("review_rounds.id"), nullable=False, unique=True)
    editor_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    recommendation = Column(String(24), nullable=False)   # accept/revise/reject（revise 对应返修）
    rationale = Column(Text, default="")
    created_at = Column(String(32), nullable=False)
    updated_at = Column(String(32), nullable=False)


class Decision(Base):
    """主编确认后发出的正式决定；不按意见票数自动生成。"""
    __tablename__ = "decisions"

    id = Column(Integer, primary_key=True)
    manuscript_id = Column(Integer, ForeignKey("manuscripts.id"), nullable=False, index=True)
    round_id = Column(Integer, ForeignKey("review_rounds.id"), nullable=False, unique=True)
    chief_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    decision = Column(String(24), nullable=False)
    letter = Column(Text, nullable=False, default="")     # 给作者的决定信（公开）
    issued_at = Column(String(32), nullable=False)

    chief_requirements = relationship("ChiefRequirement", order_by="ChiefRequirement.sort_order")


class ChiefRequirement(Base):
    """主编最终要求条目（返修时作者必须逐条回应）。"""
    __tablename__ = "chief_requirements"

    id = Column(Integer, primary_key=True)
    decision_id = Column(Integer, ForeignKey("decisions.id"), nullable=False, index=True)
    content = Column(Text, nullable=False)
    sort_order = Column(Integer, default=0)


class RevisionPackage(Base):
    """正式返修包：基于某轮决定生成；含逐条要求快照与回复；提交后生成新版本与新轮。"""
    __tablename__ = "revision_packages"

    id = Column(Integer, primary_key=True)
    manuscript_id = Column(Integer, ForeignKey("manuscripts.id"), nullable=False, index=True)
    source_round_id = Column(Integer, ForeignKey("review_rounds.id"), nullable=False)
    decision_id = Column(Integer, ForeignKey("decisions.id"), nullable=False)
    status = Column(String(16), nullable=False, default="draft")  # draft / submitted
    created_at = Column(String(32), nullable=False)
    submitted_at = Column(String(32), nullable=True)
    new_version_id = Column(Integer, ForeignKey("manuscript_versions.id"), nullable=True)
    new_round_id = Column(Integer, ForeignKey("review_rounds.id"), nullable=True)
    change_summary = Column(Text, default="")

    requirements = relationship("RevisionRequirement", back_populates="package", order_by="RevisionRequirement.sort_order")
    responses = relationship("PointResponse", back_populates="package", order_by="PointResponse.id")


class RevisionRequirement(Base):
    """返修必须回应的条目快照：首轮每条公开意见 + 主编最终要求。"""
    __tablename__ = "revision_requirements"

    id = Column(Integer, primary_key=True)
    package_id = Column(Integer, ForeignKey("revision_packages.id"), nullable=False, index=True)
    source_type = Column(String(16), nullable=False)      # point / chief
    source_ref = Column(String(96), nullable=False)      # report:{id}:point:{id} / chief:{id}
    label = Column(String(128), nullable=False)           # 如“审稿人 A · 意见 P1”（匿名标签）
    content = Column(Text, nullable=False)
    report_id = Column(Integer, nullable=True)
    point_id = Column(Integer, nullable=True)
    chief_requirement_id = Column(Integer, nullable=True)
    sort_order = Column(Integer, default=0)

    package = relationship("RevisionPackage", back_populates="requirements")


class PointResponse(Base):
    """作者对单条要求的逐点回复；未补齐可保存草稿，不可提交。"""
    __tablename__ = "point_responses"

    id = Column(Integer, primary_key=True)
    package_id = Column(Integer, ForeignKey("revision_packages.id"), nullable=False, index=True)
    requirement_id = Column(Integer, ForeignKey("revision_requirements.id"), nullable=False, index=True)
    reply = Column(Text, default="")
    resolution = Column(String(16), nullable=False, default="draft")  # changed / not_adopted / draft
    change_location = Column(Text, default="")            # 已改位置（resolution=changed 时必填）
    updated_at = Column(String(32), nullable=False)

    package = relationship("RevisionPackage", back_populates="responses")

    __table_args__ = (
        UniqueConstraint("package_id", "requirement_id", name="uq_response_req"),
    )


class PrepDraft(Base):
    """作者准备稿（试改/整理答复）：任何意见开放后即可保存，但永远不能作为正式提交。"""
    __tablename__ = "prep_drafts"

    id = Column(Integer, primary_key=True)
    manuscript_id = Column(Integer, ForeignKey("manuscripts.id"), nullable=False, index=True)
    author_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    title = Column(String(256), nullable=False, default="准备稿")
    body = Column(Text, nullable=False, default="")
    linked_refs = Column(Text, default="[]")             # 关联意见条目 ref 列表 JSON
    created_at = Column(String(32), nullable=False)
    updated_at = Column(String(32), nullable=False)

    versions = relationship("PrepDraftVersion", back_populates="draft", order_by="PrepDraftVersion.id")


class PrepDraftVersion(Base):
    """准备稿每次保存的不可变快照，用于展示“第3日试改”等改动轨迹。"""
    __tablename__ = "prep_draft_versions"

    id = Column(Integer, primary_key=True)
    draft_id = Column(Integer, ForeignKey("prep_drafts.id"), nullable=False, index=True)
    body = Column(Text, nullable=False)
    note = Column(Text, default="")
    at = Column(String(32), nullable=False)

    draft = relationship("PrepDraft", back_populates="versions")


# ================================================================
# 跨刊转投（同一出版组内两刊交接） —— 预接收（转投冻结）协议
# ================================================================

class Journal(Base):
    """虚构刊物配置：稿件类型、必填字段、报告接受规则等由刊配置提供。"""
    __tablename__ = "journals"

    id = Column(Integer, primary_key=True)
    code = Column(String(16), unique=True, nullable=False)   # 刊代码，如 TQ / DPS
    name = Column(String(96), nullable=False)                # 刊名，如《图情学报》
    group_code = Column(String(32), nullable=False)          # 出版组，如 GK_GROUP
    code_prefix = Column(String(16), nullable=False)         # 稿件号前缀，如 J2026 / S2026
    chief_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    config_json = Column(Text, nullable=False, default="{}")  # 稿件类型/必填字段/报告接受规则
    is_active = Column(Boolean, default=True, nullable=False)


class TransferRequest(Base):
    """一次跨刊转投办理：绑定稿件(work_ref)、源轮次、目标刊与材料范围。

    状态机（预接收协议）：draft → frozen → target_checking → commitment
    → awaiting_activation → active；中止 cancelled；未成 failed。
    未结束状态由 (work_ref) 部分唯一索引保证同一作品至多一条，
    从而“同一作品至多一家刊物处于可开展正式审稿的在办状态”。
    """
    __tablename__ = "transfer_requests"

    id = Column(Integer, primary_key=True)
    protocol = Column(String(24), nullable=False, default="pre_acceptance")
    status = Column(String(32), nullable=False, default="draft", index=True)

    work_ref = Column(String(64), nullable=False, index=True)
    source_journal_id = Column(Integer, ForeignKey("journals.id"), nullable=False)
    source_manuscript_id = Column(Integer, ForeignKey("manuscripts.id"), nullable=False, index=True)
    source_round_id = Column(Integer, ForeignKey("review_rounds.id"), nullable=True)
    source_editor_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    source_prior_status = Column(String(32), default="")     # 冻结前的原刊稿件状态（解冻时恢复）
    target_journal_id = Column(Integer, ForeignKey("journals.id"), nullable=False)
    target_editor_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    target_manuscript_type = Column(String(64), default="")
    target_manuscript_id = Column(Integer, ForeignKey("manuscripts.id"), nullable=True)
    target_manuscript_code = Column(String(32), default="")   # 目标生成的新稿件号

    # 材料范围（JSON 布尔）：body / identity / author_reports；confidential 固定不转
    scope_json = Column(Text, nullable=False, default="{}")
    body_snapshot = Column(Text, default="")
    figures_snapshot = Column(Text, default="[]")
    identity_snapshot_json = Column(Text, default="{}")       # 实名身份快照（仅目标编务）
    report_scope_note = Column(Text, default="")              # 缺报告/缺口说明

    # 作者分别同意（正文 / 作者身份 / 给作者的评审意见）；给编辑的保密意见默认不转
    consent_body = Column(Boolean, default=False, nullable=False)
    consent_body_at = Column(String(32), nullable=True)
    consent_identity = Column(Boolean, default=False, nullable=False)
    consent_identity_at = Column(String(32), nullable=True)
    consent_author_reports = Column(Boolean, default=False, nullable=False)
    consent_author_reports_at = Column(String(32), nullable=True)

    # 目标刊回执：缺字段清单、承诺
    missing_fields_json = Column(Text, default="[]")          # 目标核查标出的尚缺字段（不伪装完整）
    commitment_deadline = Column(String(32), nullable=True)
    commitment_at = Column(String(32), nullable=True)
    commitment_terms = Column(Text, default="")
    commitment_decided_by = Column(Integer, ForeignKey("users.id"), nullable=True)

    # 原刊关闭与激活
    source_closed_at = Column(String(32), nullable=True)
    source_closed_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    frozen_at = Column(String(32), nullable=True)
    activated_at = Column(String(32), nullable=True)
    cancelled_at = Column(String(32), nullable=True)
    failed_at = Column(String(32), nullable=True)
    fail_reason = Column(Text, default="")
    needs_source_action = Column(Boolean, default=False, nullable=False)  # 冻结/失败后由原刊明确处理
    request_note = Column(Text, default="")
    duplicate_of_id = Column(Integer, ForeignKey("transfer_requests.id"), nullable=True)

    created_at = Column(String(32), nullable=False)
    updated_at = Column(String(32), nullable=False)

    receipts = relationship("TransferReceipt", back_populates="transfer", order_by="TransferReceipt.id")
    checks = relationship("TransferCheckRecord", back_populates="transfer", order_by="TransferCheckRecord.id")
    report_consents = relationship("TransferReportConsent", back_populates="transfer", order_by="TransferReportConsent.id")
    imported_reports = relationship("TransferImportedReport", back_populates="transfer", order_by="TransferImportedReport.id")

    __table_args__ = (
        # 同一作品至多一条“未结束”转投（active 视为已定稿归属，不在此列）。
        Index(
            "uq_work_open_transfer",
            "work_ref",
            unique=True,
            sqlite_where=text(
                "status IN ('draft','frozen','target_checking','commitment','awaiting_activation')"
            ),
        ),
    )


class TransferReceipt(Base):
    """两刊相互传递的收据账本：目标收包、重复包、拒收、承诺、原刊关闭、激活、可带走材料。"""
    __tablename__ = "transfer_receipts"

    id = Column(Integer, primary_key=True)
    transfer_id = Column(Integer, ForeignKey("transfer_requests.id"), nullable=False, index=True)
    seq_no = Column(Integer, nullable=False, default=0)
    kind = Column(String(24), nullable=False, index=True)
    from_journal_id = Column(Integer, ForeignKey("journals.id"), nullable=True)
    to_journal_id = Column(Integer, ForeignKey("journals.id"), nullable=True)
    delivery_state = Column(String(16), nullable=False, default="delivered")  # delivered / lost
    detail = Column(Text, default="")
    at = Column(String(32), nullable=False)

    transfer = relationship("TransferRequest", back_populates="receipts")


class TransferCheckRecord(Base):
    """两刊已做的核查：原刊范围核查、目标刊材料核查（保留为未采用记录，不宣称零成本）。"""
    __tablename__ = "transfer_check_records"

    id = Column(Integer, primary_key=True)
    transfer_id = Column(Integer, ForeignKey("transfer_requests.id"), nullable=False, index=True)
    journal_id = Column(Integer, ForeignKey("journals.id"), nullable=False)
    kind = Column(String(24), nullable=False)                 # source_scope / target_material
    checked_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    checked_by_name = Column(String(64), default="")
    started_at = Column(String(32), nullable=True)
    day_index = Column(Integer, default=0)
    outcome = Column(String(24), nullable=False, default="completed")  # pending / completed / retained_unused
    material_state = Column(String(16), default="")           # complete / incomplete
    note = Column(Text, default="")

    transfer = relationship("TransferRequest", back_populates="checks")


class TransferReportConsent(Base):
    """原审稿人对“该份报告向指定目标刊使用”的单独许可；作者同意不能替代该授权。"""
    __tablename__ = "transfer_report_consents"

    id = Column(Integer, primary_key=True)
    transfer_id = Column(Integer, ForeignKey("transfer_requests.id"), nullable=False, index=True)
    report_id = Column(Integer, ForeignKey("review_reports.id"), nullable=False, index=True)
    reviewer_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    target_journal_id = Column(Integer, ForeignKey("journals.id"), nullable=False)
    granted = Column(Boolean, default=False, nullable=False)
    granted_at = Column(String(32), nullable=True)
    revoked_at = Column(String(32), nullable=True)
    revoke_reason = Column(Text, default="")
    decision = Column(String(24), nullable=False, default="pending")  # pending / adopted / declined
    decision_note = Column(Text, default="")
    decided_at = Column(String(32), nullable=True)

    transfer = relationship("TransferRequest", back_populates="report_consents")

    __table_args__ = (
        UniqueConstraint("transfer_id", "report_id", name="uq_transfer_report_consent"),
    )


class TransferImportedReport(Base):
    """目标刊沿用的报告记录：保留原报告出处，禁止回环导致同一报告被当作两份独立意见。"""
    __tablename__ = "transfer_imported_reports"

    id = Column(Integer, primary_key=True)
    transfer_id = Column(Integer, ForeignKey("transfer_requests.id"), nullable=False, index=True)
    source_report_id = Column(Integer, ForeignKey("review_reports.id"), nullable=False)
    target_manuscript_id = Column(Integer, ForeignKey("manuscripts.id"), nullable=False, index=True)
    target_journal_id = Column(Integer, ForeignKey("journals.id"), nullable=False)
    provenance_label = Column(String(128), default="")        # 原报告出处说明
    imported_at = Column(String(32), nullable=False)

    transfer = relationship("TransferRequest", back_populates="imported_reports")

    __table_args__ = (
        UniqueConstraint("transfer_id", "source_report_id", name="uq_transfer_imported"),
    )
