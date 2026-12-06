"""全局常量：角色、稿件/轮次/邀约/报告状态机。

本平台为本地虚构演示系统：所有时间均由“可推进模拟时钟”产生，
所有账号、机构、正文、图表均为虚构数据，不连接任何外部邮箱或论文数据库。
"""

ROLE_AUTHOR = "author"
ROLE_EDITOR = "editor"
ROLE_REVIEWER = "reviewer"
ROLE_CHIEF = "chief"

ROLE_LABELS = {
    ROLE_AUTHOR: "通讯作者",
    ROLE_EDITOR: "责任编辑",
    ROLE_REVIEWER: "审稿人",
    ROLE_CHIEF: "主编",
}

# ---- 稿件状态 ----
MS_SUBMITTED = "submitted"              # 已投稿，等待责任编辑匿名检查
MS_ANONYMITY_FIX = "anonymity_fix"       # 匿名材料被退回，作者补正
MS_REVIEWING = "reviewing"               # 评审轮进行中（邀稿/审稿/齐备/已建议）
MS_REVISION = "revision_requested"      # 主编已作返修决定，作者处理正式返修
MS_ACCEPTED = "accepted"                 # 主编确认录用
MS_REJECTED = "rejected"                 # 主编确认拒稿
MS_WITHDRAWN = "withdrawn"               # 作者撤稿

MS_STATUS_LABELS = {
    MS_SUBMITTED: "待匿名检查",
    MS_ANONYMITY_FIX: "匿名补正中",
    MS_REVIEWING: "评审中",
    MS_REVISION: "返修中",
    MS_ACCEPTED: "已录用",
    MS_REJECTED: "已拒稿",
    MS_WITHDRAWN: "已撤稿",
}

# ---- 评审轮状态 ----
RND_ANON_CHECK = "anonymity_check"       # 新稿匿名检查（新一轮）
RND_RECRUITING = "recruiting"            # 候选核准 / 发邀请 / 补空席
RND_REVIEWING = "reviewing"              # 已有审稿人接受
RND_REPORTS_READY = "reports_ready"      # 两份有效报告齐备
RND_RECOMMENDED = "recommended"          # 责任编辑已提出建议
RND_DECIDED = "decided"                  # 主编已确认决定
RND_CLOSED_WITHDRAWN = "closed_withdrawn"

RND_STATUS_LABELS = {
    RND_ANON_CHECK: "匿名检查",
    RND_RECRUITING: "组轮邀稿",
    RND_REVIEWING: "审稿中",
    RND_REPORTS_READY: "报告齐备",
    RND_RECOMMENDED: "编辑已建议",
    RND_DECIDED: "决定已发",
    RND_CLOSED_WITHDRAWN: "撤稿关闭",
}

# ---- 邀约 / 评审任务状态 ----
ASG_PENDING = "pending"          # 待回复
ASG_ACCEPTED = "accepted"        # 已接受（正式席位任务，未交报告）
ASG_SUBMITTED = "submitted"      # 已接受且已提交正式报告
ASG_REJECTED = "rejected"        # 审稿人拒绝
ASG_TIMEOUT = "timed_out"        # 超时未回复
ASG_WITHDRAWN = "withdrawn"      # 撤回（编辑撤邀约 / 审稿人接受后退出 / 撤稿关闭 / 报告失效）
ASG_CLOSED_FULL = "closed_full"  # 争最后一席落败，席位已满自动关闭

ASG_STATUS_LABELS = {
    ASG_PENDING: "待回复",
    ASG_ACCEPTED: "已接受",
    ASG_SUBMITTED: "已提交报告",
    ASG_REJECTED: "已拒绝",
    ASG_TIMEOUT: "已超时",
    ASG_WITHDRAWN: "已撤回/退出",
    ASG_CLOSED_FULL: "席位已满关闭",
}

# 占据正式席位的状态（每轮至多 2 个）
FORMAL_ASG_STATUSES = (ASG_ACCEPTED, ASG_SUBMITTED)

# ---- 报告发放状态（本系统只采用“逐份审看后单独开放”一种协议）----
REL_UNRELEASED = "unreleased"   # 审稿人已交，责任编辑尚未审看开放
REL_RELEASED = "released"       # 经编辑审看，已单独开放给作者

# ---- 主编决定 ----
DEC_ACCEPT = "accept"
DEC_MINOR = "minor_revise"
DEC_MAJOR = "major_revise"
DEC_REJECT = "reject"

DECISION_LABELS = {
    DEC_ACCEPT: "接收",
    DEC_MINOR: "小修后接收",
    DEC_MAJOR: "大修后再审",
    DEC_REJECT: "拒稿",
}

# 回复逐条处理方式
RES_CHANGED = "changed"                # 已按意见修改（须填位置）
RES_NOT_ADOPTED = "not_adopted"       # 未采纳（须说明理由）
RES_DRAFT = "draft"                   # 草稿/未完成

# 模拟时钟起点：虚构故事第 1 日 09:00（2026-03-02 周一）
SIM_BASE_ISO = "2026-03-02T09:00:00"

# 邀请回复时限（模拟天）
INVITATION_DEADLINE_DAYS = 5

# ================================================================
# 跨刊转投（同一出版组内两刊之间的稿件交接）
# ----------------------------------------------------------------
# 本系统只采用一种完整交接协议：**预接收（转投冻结）协议**
#   draft → frozen（原刊转投冻结，禁止新正式审稿）
#         → target_checking（目标刊只读核查，至少 TR_CHECK_DAYS 日）
#         → commitment（目标刊出有期限的条件接收承诺）
#         → source 确认关闭（回执）→ awaiting_activation
#         → active（目标激活，正式归属移交）
# 反例：作者中止 → cancelled；目标拒收 / 承诺过期 → failed。
# 关键不变量：同一作品（work_ref）在任一时刻至多一家刊物处于
# “可开展正式审稿”的在办状态；原刊一经正式关闭不自动复活。
# ================================================================

TRANSFER_PROTOCOL = "pre_acceptance"
TRANSFER_PROTOCOL_LABEL = "预接收（转投冻结）协议"

# —— 转投办理状态 ——
TR_DRAFT = "draft"                             # 作者起草/填写同意项
TR_FROZEN = "frozen"                           # 原刊转投冻结，目标尚未接收
TR_TARGET_CHECKING = "target_checking"         # 目标已收包，只读核查中
TR_COMMITMENT = "commitment"                   # 目标已出有期限条件接收承诺
TR_AWAITING_ACTIVATION = "awaiting_activation"  # 原刊已关闭，待回执送达后激活
TR_ACTIVE = "active"                           # 交接完成，目标激活
TR_CANCELLED = "cancelled"                     # 作者中止（保留未采用核查记录）
TR_FAILED = "failed"                           # 目标拒收 / 承诺过期 / 无法关闭

TR_STATUS_LABELS = {
    TR_DRAFT: "作者起草（同意项未齐）",
    TR_FROZEN: "原刊转投冻结（禁止新审稿）",
    TR_TARGET_CHECKING: "目标刊只读核查中",
    TR_COMMITMENT: "目标条件接收承诺（有期限）",
    TR_AWAITING_ACTIVATION: "原刊已关闭 · 待回执后激活",
    TR_ACTIVE: "交接完成 · 目标已激活",
    TR_CANCELLED: "作者中止（核查记录保留）",
    TR_FAILED: "转投未成（需原刊明确处理）",
}

# 视为“未结束”的转投状态（受 work_ref 唯一约束保护，同一作品只允许一条）
TR_OPEN_STATUSES = (TR_DRAFT, TR_FROZEN, TR_TARGET_CHECKING, TR_COMMITMENT,
                    TR_AWAITING_ACTIVATION, TR_ACTIVE)

# —— 材料转交范围 ——
SCOPE_BODY = "body"                 # 匿名正文与图表
SCOPE_IDENTITY = "identity"         # 作者实名身份（仅目标编务）
SCOPE_AUTHOR_REPORTS = "author_reports"  # 已向作者开放的评审意见
SCOPE_CONFIDENTIAL = "confidential"      # 给编辑的保密意见：默认不转、固定不转

SCOPE_LABELS = {
    SCOPE_BODY: "匿名正文与图表清单",
    SCOPE_IDENTITY: "作者实名与机构身份",
    SCOPE_AUTHOR_REPORTS: "给作者的已开放评审意见",
    SCOPE_CONFIDENTIAL: "给编辑的保密意见（默认不转 · 固定）",
}

# —— 转投收据类型（两刊互传的收据账本）——
RCPT_TARGET_RECEIVED = "target_received"
RCPT_DUPLICATE_DELIVERY = "duplicate_delivery"
RCPT_TARGET_REJECTED = "target_rejected"
RCPT_COMMITMENT = "commitment"
RCPT_SOURCE_CLOSURE = "source_closure"
RCPT_ACTIVATION = "activation"
RCPT_CARRIED_AWAY = "carried_away"
RCPT_CANCELLED = "cancelled"

RCPT_LABELS = {
    RCPT_TARGET_RECEIVED: "目标刊收到材料包",
    RCPT_DUPLICATE_DELIVERY: "目标刊收到重复材料包（幂等）",
    RCPT_TARGET_REJECTED: "目标刊不予接收",
    RCPT_COMMITMENT: "目标刊条件接收承诺",
    RCPT_SOURCE_CLOSURE: "原刊正式关闭回执",
    RCPT_ACTIVATION: "目标刊激活并接手",
    RCPT_CARRIED_AWAY: "作者可带走材料与说明",
    RCPT_CANCELLED: "作者中止转投",
}

# —— 核查记录类型 ——
CHECK_SOURCE_SCOPE = "source_scope"       # 原刊初审：范围不符，同意转投
CHECK_TARGET_MATERIAL = "target_material" # 目标刊：材料/字段核查

CHECK_LABELS = {
    CHECK_SOURCE_SCOPE: "原刊范围核查",
    CHECK_TARGET_MATERIAL: "目标刊材料核查",
}

# —— 转投相关稿件 / 轮次状态 ——
MS_TRANSFER_FROZEN = "transfer_frozen"     # 原刊转投冻结（禁止新正式审稿）
MS_TRANSFER_CLOSED = "transfer_closed"     # 原刊已按转投正式关闭（不自动复活）
MS_TRANSFER_ACTIVE = "transfer_active"     # 目标刊已激活接手的稿件状态
RND_TRANSFER_FROZEN = "transfer_frozen"

MS_STATUS_LABELS[MS_TRANSFER_FROZEN] = "转投冻结"
MS_STATUS_LABELS[MS_TRANSFER_CLOSED] = "已转投关闭"
MS_STATUS_LABELS[MS_TRANSFER_ACTIVE] = "转投接手（目标刊）"

RND_STATUS_LABELS[RND_TRANSFER_FROZEN] = "转投冻结"

# 目标刊材料核查最短天数（“核查需 2 日”）
TR_CHECK_DAYS = 2
# 条件接收承诺默认有效期（模拟天）
TR_COMMITMENT_VALID_DAYS = 7
