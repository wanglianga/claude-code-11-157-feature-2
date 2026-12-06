"""跨刊转投接口（作者 / 原刊编辑 / 目标刊编辑 / 审稿人 / 主编）。"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app import services, transfers
from app.database import get_db
from app.deps import current_user, require_roles
from app.models import Journal, Manuscript, ReviewReport, TransferRequest, User
from app.schemas import (
    TransferClosureIn,
    TransferCommitmentIn,
    TransferCompleteIn,
    TransferConsentIn,
    TransferConsentReportIn,
    TransferCreateIn,
    TransferAdoptIn,
    TransferReasonIn,
    TransferReceiveIn,
    TransferRejectIn,
    TransferResendIn,
    TransferSuppIn,
)
from app.transfer_serializers import (
    journal_list_item,
    transfer_author_view,
    transfer_chief_view,
    transfer_editor_view,
    transfer_reviewer_view,
    transfer_target_view,
)

router = APIRouter(prefix="/api/transfer", tags=["transfer"])


def _tr(db: Session, transfer_id: int) -> TransferRequest:
    return transfers.get_transfer_or_404(db, transfer_id)


# ---------------------------------------------------------------- 刊物与配置（公开只读）

@router.get("/journals")
def list_journals(db: Session = Depends(get_db), _: User = Depends(current_user)):
    return {"journals": [journal_list_item(db, j) for j in db.query(Journal).order_by(Journal.id).all()]}


@router.get("/journals/{journal_id}")
def get_journal_config(journal_id: int, db: Session = Depends(get_db), _: User = Depends(current_user)):
    return journal_list_item(db, transfers.get_journal(db, journal_id))


# ---------------------------------------------------------------- 作者

@router.get("/mine")
def author_my_transfers(db: Session = Depends(get_db), user: User = Depends(require_roles("author"))):
    rows = transfers.transfers_for_author(db, user)
    return {"transfers": [transfer_author_view(db, tr) for tr in rows]}


@router.post("/manuscripts/{manuscript_id}")
def create_transfer(manuscript_id: int, body: TransferCreateIn, db: Session = Depends(get_db),
                    user: User = Depends(require_roles("author"))):
    m = services.get_manuscript_or_404(db, manuscript_id)
    if m.author_id != user.id:
        raise HTTPException(status_code=403, detail="只能转投本人投稿的稿件")
    tr = transfers.create_transfer(db, m, user, body)
    return transfer_author_view(db, tr)


@router.get("/{transfer_id}")
def get_transfer(transfer_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    tr = _tr(db, transfer_id)
    if user.role == "author" and transfers.is_author_of(db, tr, user):
        return transfer_author_view(db, tr)
    if user.role == "editor" and (transfers.is_source_editor(db, tr, user) or transfers.is_target_editor(db, tr, user)):
        return transfer_editor_view(db, tr, user)
    if user.role == "reviewer":
        return transfer_reviewer_view(db, tr, user)
    if user.role == "chief":
        return transfer_chief_view(db, tr)
    raise HTTPException(status_code=403, detail="无权查看该转投办理")


@router.patch("/{transfer_id}/consents")
def update_consents(transfer_id: int, body: TransferConsentIn, db: Session = Depends(get_db),
                    user: User = Depends(require_roles("author"))):
    tr = _tr(db, transfer_id)
    return transfer_author_view(db, transfers.update_consents(db, tr, user, body))


@router.patch("/{transfer_id}/scope")
def update_scope(transfer_id: int, body: TransferSuppIn, db: Session = Depends(get_db),
                 user: User = Depends(require_roles("author"))):
    tr = _tr(db, transfer_id)
    return transfer_author_view(db, transfers.update_scope(db, tr, user, body))


@router.post("/{transfer_id}/submit")
def submit(transfer_id: int, db: Session = Depends(get_db), user: User = Depends(require_roles("author"))):
    tr = _tr(db, transfer_id)
    return transfer_author_view(db, transfers.submit_for_transfer(db, tr, user))


@router.post("/{transfer_id}/cancel")
def cancel(transfer_id: int, body: TransferReasonIn, db: Session = Depends(get_db),
           user: User = Depends(require_roles("author"))):
    tr = _tr(db, transfer_id)
    return transfer_author_view(db, transfers.cancel_transfer(db, tr, user, body.reason))


# ---------------------------------------------------------------- 目标刊编辑

@router.get("/target/queue")
def target_queue(db: Session = Depends(get_db), user: User = Depends(require_roles("editor"))):
    rows = transfers.transfers_for_editor(db, user)
    out = []
    for tr in rows:
        if transfers.is_target_editor(db, tr, user):
            out.append(transfer_target_view(db, tr))
    return {"transfers": out}


@router.post("/{transfer_id}/target/receive")
def target_receive(transfer_id: int, body: TransferReceiveIn | None = None, db: Session = Depends(get_db),
                   user: User = Depends(require_roles("editor"))):
    tr = _tr(db, transfer_id)
    dup = bool(body.duplicate) if body else False
    return transfer_target_view(db, transfers.target_receive(db, tr, user, dup))


@router.post("/{transfer_id}/target/complete-check")
def target_complete_check(transfer_id: int, body: TransferCompleteIn, db: Session = Depends(get_db),
                          user: User = Depends(require_roles("editor"))):
    tr = _tr(db, transfer_id)
    return transfer_target_view(db, transfers.target_complete_check(db, tr, user, body.missing_fields, body.note))


@router.post("/{transfer_id}/target/commitment")
def target_commitment(transfer_id: int, body: TransferCommitmentIn, db: Session = Depends(get_db),
                      user: User = Depends(require_roles("editor"))):
    tr = _tr(db, transfer_id)
    return transfer_target_view(db, transfers.target_commitment(db, tr, user, body.valid_days, body.terms))


@router.post("/{transfer_id}/target/reject")
def target_reject(transfer_id: int, body: TransferRejectIn, db: Session = Depends(get_db),
                  user: User = Depends(require_roles("editor"))):
    tr = _tr(db, transfer_id)
    return transfer_target_view(db, transfers.target_reject(db, tr, user, body.reason))


@router.post("/{transfer_id}/target/activate")
def target_activate(transfer_id: int, db: Session = Depends(get_db),
                    user: User = Depends(require_roles("editor"))):
    tr = _tr(db, transfer_id)
    return transfer_target_view(db, transfers.target_activate(db, tr, user))


@router.post("/{transfer_id}/target/reports/{report_id}/adopt")
def target_adopt(transfer_id: int, report_id: int, body: TransferAdoptIn, db: Session = Depends(get_db),
                 user: User = Depends(require_roles("editor"))):
    tr = _tr(db, transfer_id)
    r = db.get(ReviewReport, report_id)
    if r is None:
        raise HTTPException(status_code=404, detail="报告不存在")
    transfers.adopt_report(db, tr, r, user, body.adopt, body.note)
    return transfer_target_view(db, tr)


# ---------------------------------------------------------------- 原刊编辑

@router.get("/source/queue")
def source_queue(db: Session = Depends(get_db), user: User = Depends(require_roles("editor"))):
    rows = transfers.transfers_for_editor(db, user)
    out = []
    for tr in rows:
        if transfers.is_source_editor(db, tr, user):
            out.append(transfer_editor_view(db, tr, user))
    return {"transfers": out}


@router.post("/{transfer_id}/source/close")
def source_close(transfer_id: int, body: TransferClosureIn, db: Session = Depends(get_db),
                 user: User = Depends(require_roles("editor"))):
    tr = _tr(db, transfer_id)
    return transfer_editor_view(db, transfers.source_confirm_closure(db, tr, user, body.reason), user)


@router.post("/{transfer_id}/source/unfreeze")
def source_unfreeze(transfer_id: int, body: TransferReasonIn, db: Session = Depends(get_db),
                    user: User = Depends(require_roles("editor"))):
    tr = _tr(db, transfer_id)
    return transfer_editor_view(db, transfers.source_unfreeze(db, tr, user, body.reason), user)


@router.post("/{transfer_id}/source/resend-receipt")
def source_resend(transfer_id: int, body: TransferResendIn, db: Session = Depends(get_db),
                  user: User = Depends(require_roles("editor"))):
    tr = _tr(db, transfer_id)
    return transfer_editor_view(db, transfers.resend_closure_receipt(db, tr, user, body.note), user)


# ---------------------------------------------------------------- 审稿人：报告许可

@router.get("/reviewer/consents")
def reviewer_consents(db: Session = Depends(get_db), user: User = Depends(require_roles("reviewer"))):
    out = []
    for tr in transfers.transfers_for_reviewer(db, user):
        view = transfer_reviewer_view(db, tr, user)
        if view["report_consents"]:
            out.append(view)
    return {"transfers": out}


@router.post("/{transfer_id}/reports/{report_id}/consent")
def set_report_consent(transfer_id: int, report_id: int, body: TransferConsentReportIn,
                       db: Session = Depends(get_db), user: User = Depends(require_roles("reviewer"))):
    tr = _tr(db, transfer_id)
    r = db.get(ReviewReport, report_id)
    if r is None:
        raise HTTPException(status_code=404, detail="报告不存在")
    transfers.set_report_consent(db, tr, r, user, body.granted, body.reason)
    return transfer_reviewer_view(db, tr, user)


# ---------------------------------------------------------------- 主编：总览 + 演示工具

@router.get("/chief/overview")
def overview(db: Session = Depends(get_db), user: User = Depends(require_roles("chief"))):
    rows = transfers.all_transfers(db)
    out = []
    for tr in rows:
        view = transfer_chief_view(db, tr)
        view["source_manuscript"] = {"id": tr.source_manuscript_id,
                                     "code": (db.get(Manuscript, tr.source_manuscript_id).code
                                              if db.get(Manuscript, tr.source_manuscript_id) else "")}
        out.append(view)
    return {"transfers": out}


@router.post("/{transfer_id}/simulate/receipt-lost")
def simulate_receipt_lost(transfer_id: int, db: Session = Depends(get_db),
                          user: User = Depends(require_roles("chief"))):
    """演示/测试：模拟原刊关闭回执丢失，目标因此不能激活。"""
    tr = _tr(db, transfer_id)
    r = transfers.mark_closure_receipt_lost(db, tr)
    if r is None:
        raise HTTPException(status_code=400, detail="当前没有已送达的关闭回执可标记丢失")
    return {"ok": True, "receipt_id": r.id, "delivery_state": r.delivery_state}
