"""跨刊转投（预接收协议）业务与不变量测试。"""
import os
import threading

from app.database import SessionLocal
from app.models import (
    Manuscript,
    ReviewReport,
    TransferReceipt,
    TransferReportConsent,
    TransferRequest,
    User,
)
from tests.helpers import (
    accept,
    api,
    fix_and_pass_initial,
    invite,
    login,
    pending_assignment,
    release_all_round_reports,
    simple_report,
    submit_report,
)

TGT_EDITOR = "reviewer_target_wang"
TGT_CHIEF = "chief_target_qin"


def _login_extra(client):
    te, _ = login(client, TGT_EDITOR)
    tc, _ = login(client, TGT_CHIEF)
    return te, tc


def _setup_round_with_reports(client, T, two_reports=True):
    rv = fix_and_pass_initial(client, T)
    r1 = rv["round_id"]
    invite(client, T, r1, "rev_wang")
    invite(client, T, r1, "rev_li")
    w = pending_assignment(client, T, "rev_wang", r1)
    l = pending_assignment(client, T, "rev_li", r1)
    accept(client, T, "rev_wang", w["assignment_id"])
    accept(client, T, "rev_li", l["assignment_id"])
    w_rep = submit_report(client, T, "rev_wang", w["assignment_id"],
                          simple_report("W_REPORT_MARK 合并图1图2", secret="W_CONF_SECRET_MARK"))
    api(client, "POST", f"/api/editor/reports/{w_rep['id']}/release", T["editor_chen"]["token"],
        json={"editor_note": "开放"})
    l_rep = None
    if two_reports:
        l_rep = submit_report(client, T, "rev_li", l["assignment_id"],
                              simple_report("L_REPORT_MARK 保留两图", secret="L_CONF_SECRET_MARK"))
        api(client, "POST", f"/api/editor/reports/{l_rep['id']}/release", T["editor_chen"]["token"],
            json={"editor_note": "开放"})
    return r1, w_rep, l_rep


def _target_journal_id(client, T):
    js = api(client, "GET", "/api/transfer/journals", T["linzy"]["token"]).json()["journals"]
    return [j for j in js if j["code"] == "DPS"][0]["id"]


def test_author_transfer_view_hides_reviewer_identity_and_confidential(client, T):
    tgt_editor_tok, _ = _login_extra(client)
    r1, w_rep, l_rep = _setup_round_with_reports(client, T)
    tj = _target_journal_id(client, T)
    tr = api(client, "POST", "/api/transfer/manuscripts/1", T["linzy"]["token"], json={
        "target_journal_id": tj, "scope_body": True, "scope_identity": True, "scope_author_reports": True}).json()
    api(client, "POST", f"/api/transfer/{tr['id']}/reports/{w_rep['id']}/consent", T["rev_wang"]["token"],
        json={"granted": True})
    api(client, "POST", f"/api/transfer/{tr['id']}/submit", T["linzy"]["token"])
    api(client, "POST", f"/api/transfer/{tr['id']}/target/receive", tgt_editor_tok, json={})

    mine = api(client, "GET", "/api/transfer/mine", T["linzy"]["token"]).text
    for leak in ["王佩珊", "李敬之", "rev_wang", "rev_li", "临澜大学", "衡川研究院", "W_CONF_SECRET_MARK", "L_CONF_SECRET_MARK"]:
        assert leak not in mine, f"作者转投视图泄漏：{leak}"
    # 目标刊仍看不到给编辑的保密栏
    tgt = api(client, "GET", f"/api/transfer/{tr['id']}", tgt_editor_tok).text
    assert "W_CONF_SECRET_MARK" not in tgt and "confidential_note" not in tgt


def test_transfer_preacceptance_happy_path_and_invariants(client, T):
    tgt_editor_tok, _ = _login_extra(client)
    r1, w_rep, l_rep = _setup_round_with_reports(client, T)
    tj = _target_journal_id(client, T)

    # 作者发起转投（起草）；可发意见计划转交，身份暂不同意
    tr = api(client, "POST", "/api/transfer/manuscripts/1", T["linzy"]["token"], json={
        "target_journal_id": tj, "target_type": "数据研究论文",
        "scope_body": True, "scope_identity": False, "scope_author_reports": True,
        "note": "原刊认为范围不符，经同意转同组目标刊"}).json()
    assert tr["status"] == "draft"
    assert tr["confidential_not_transferred"] is True
    # 保密意见的 scope 项固定不计入
    conf_scope = [s for s in tr["scope"] if s["key"] == "confidential"][0]
    assert conf_scope["included"] is False
    # 未同意身份 → 目标必填字段“identity”应列为尚缺
    assert "identity" in tr["missing_fields"]

    # 作者提交 → 原刊转投冻结
    tr = api(client, "POST", f"/api/transfer/{tr['id']}/submit", T["linzy"]["token"]).json()
    assert tr["status"] == "frozen"
    d = api(client, "GET", "/api/editor/manuscripts/1", T["editor_chen"]["token"]).json()
    assert d["status"] == "transfer_frozen"
    # 冻结期间原刊不能新发邀请 / 接受 / 交报告
    api(client, "POST", f"/api/editor/rounds/{r1}/invitations", T["editor_chen"]["token"],
        json={"reviewer_id": T["rev_zhao"]["user"]["id"]}, expect=409)
    # 目标收包并只读核查
    recv = api(client, "POST", f"/api/transfer/{tr['id']}/target/receive", tgt_editor_tok, json={}).json()
    assert recv["status"] == "target_checking"
    # 目标看到：身份为空（未同意），可发报告尚未获审稿人许可 → withheld
    assert recv["package"]["identity"] == {}
    assert recv["package_summary"]["withheld_report_count"] >= 1
    assert recv["package_summary"]["confidential_included"] is False
    assert recv["package"]["body"] and "W_CONF_SECRET_MARK" not in recv["package"]["body"]
    # 核查未满 2 日不能完成
    api(client, "POST", f"/api/transfer/{tr['id']}/target/complete-check", tgt_editor_tok,
        json={"missing_fields": ["identity"], "note": "缺身份"}, expect=409)

    # 审稿人对“指定目标刊”逐份许可（作者同意不能替代）
    api(client, "POST", f"/api/transfer/{tr['id']}/reports/{w_rep['id']}/consent",
        T["rev_wang"]["token"], json={"granted": True, "reason": "同意向目标刊使用"})
    api(client, "POST", f"/api/transfer/{tr['id']}/reports/{l_rep['id']}/consent",
        T["rev_li"]["token"], json={"granted": True, "reason": "同意向目标刊使用"})

    # 推进 2 日 → 目标完成核查（材料仍有 identity 缺口，标清尚缺）
    api(client, "POST", "/api/demo/clock/advance", T["chief_zhou"]["token"], json={"days": 2})
    comp = api(client, "POST", f"/api/transfer/{tr['id']}/target/complete-check", tgt_editor_tok,
               json={"missing_fields": [], "note": "材料核查"}).json()
    assert comp["status"] == "target_checking"
    assert "identity" in comp["missing_fields"], "未同意身份的缺口必须标清，不伪装完整"
    # 获准报告要点现在对目标可见
    cons = [c for c in comp["report_consents"] if c["granted"]]
    assert cons and all(c["report"] is not None for c in cons)

    # 目标出有期限条件接收承诺
    commit = api(client, "POST", f"/api/transfer/{tr['id']}/target/commitment", tgt_editor_tok,
                 json={"valid_days": 5, "terms": "条件接收，沿用获准报告"}).json()
    assert commit["status"] == "commitment" and commit["commitment_deadline"]

    # 原刊确认关闭 → 回执 → 待激活
    closed = api(client, "POST", f"/api/transfer/{tr['id']}/source/close", T["editor_chen"]["token"],
                 json={"reason": "按转投正式关闭", "confirm": True}).json()
    assert closed["status"] == "awaiting_activation"
    d = api(client, "GET", "/api/editor/manuscripts/1", T["editor_chen"]["token"]).json()
    assert d["status"] == "transfer_closed"

    # 目标激活 → 生成新稿件号，保留作品关联与原报告出处
    act = api(client, "POST", f"/api/transfer/{tr['id']}/target/activate", tgt_editor_tok).json()
    assert act["status"] == "active" and act["target_manuscript_code"].startswith("S2026-")
    # 唯一在办：原刊不复活，目标接管
    assert act["work_ref"] == "W-J2026-001"
    # 目标沿用获准报告并记出处
    adopted = api(client, "POST", f"/api/transfer/{tr['id']}/target/reports/{w_rep['id']}/adopt",
                  tgt_editor_tok, json={"adopt": True, "note": "沿用"}).json()
    wc = [c for c in adopted["report_consents"] if c["report_id"] == w_rep["id"]][0]
    assert wc["decision"] == "adopted"

    # 收据账本完整：目标收包、承诺、来源关闭、激活
    kinds = {r["kind"] for r in adopted["receipts"]}
    assert {"target_received", "commitment", "source_closure", "activation"} <= kinds
    # 统计：预接收协议下无在办正式审稿的窗口 ≈ 0 日；两刊均已做核查
    assert adopted["timing"]["no_active_window_days"] == 0
    assert adopted["timing"]["checks_done_total"] >= 2  # 原刊范围核查 + 目标材料核查

    # 目标接案后为唯一在办刊物：可走目标刊自己的匿名门并启动第1轮
    tgt_mid = act["target_manuscript_id"]
    tgt_detail = api(client, "GET", f"/api/editor/manuscripts/{tgt_mid}", tgt_editor_tok).json()
    assert tgt_detail["responsible_editor"]["username"] == TGT_EDITOR
    assert tgt_detail["origin_code"] == "J2026-001"
    rv_t = api(client, "POST", f"/api/editor/manuscripts/{tgt_mid}/anonymity-review", tgt_editor_tok,
               json={"decision": "pass", "comment": "目标刊匿名门通过"}).json()
    assert rv_t["round_id"], "目标接案后应能启动自己的正式评审轮"

    # 不变量：作品原稿不再在办，原刊状态为转投关闭
    db = SessionLocal()
    try:
        m = db.get(Manuscript, 1)
        assert m.status == "transfer_closed"
        open_trs = db.query(TransferRequest).filter(
            TransferRequest.work_ref == "W-J2026-001",
            TransferRequest.status.in_(("draft", "frozen", "target_checking", "commitment", "awaiting_activation")),
        ).all()
        assert len(open_trs) == 0
    finally:
        db.close()


def test_report_permission_revoked_midway_not_sent_and_drops_from_package(client, T):
    tgt_editor_tok, _ = _login_extra(client)
    r1, w_rep, l_rep = _setup_round_with_reports(client, T)
    tj = _target_journal_id(client, T)
    tr = api(client, "POST", "/api/transfer/manuscripts/1", T["linzy"]["token"], json={
        "target_journal_id": tj, "scope_body": True, "scope_identity": True,
        "scope_author_reports": True}).json()
    api(client, "PATCH", f"/api/transfer/{tr['id']}/consents", T["linzy"]["token"],
        json={"identity": True})
    tr = api(client, "POST", f"/api/transfer/{tr['id']}/submit", T["linzy"]["token"]).json()

    # 审稿人先许可，再中途撤回
    api(client, "POST", f"/api/transfer/{tr['id']}/reports/{w_rep['id']}/consent",
        T["rev_wang"]["token"], json={"granted": True})
    api(client, "POST", f"/api/transfer/{tr['id']}/reports/{w_rep['id']}/consent",
        T["rev_wang"]["token"], json={"granted": False, "reason": "重新考虑后撤回"})

    view = api(client, "POST", f"/api/transfer/{tr['id']}/target/receive", tgt_editor_tok, json={}).json()
    wc = [c for c in view["report_consents"] if c["report_id"] == w_rep["id"]][0]
    assert wc["report"] is None, "撤回后报告内容不得送出"
    assert "许可" in wc["withheld_reason"]
    # 缺口应含“报告#id”
    assert any(f'报告#{w_rep["id"]}' in f for f in view["missing_fields"])


def test_commitment_expiry_fails_and_source_needs_explicit_action(client, T):
    tgt_editor_tok, _ = _login_extra(client)
    r1, w_rep, l_rep = _setup_round_with_reports(client, T)
    tj = _target_journal_id(client, T)
    tr = api(client, "POST", "/api/transfer/manuscripts/1", T["linzy"]["token"], json={
        "target_journal_id": tj, "scope_body": True, "scope_identity": True, "scope_author_reports": True}).json()
    api(client, "PATCH", f"/api/transfer/{tr['id']}/consents", T["linzy"]["token"], json={"identity": True})
    tr = api(client, "POST", f"/api/transfer/{tr['id']}/submit", T["linzy"]["token"]).json()
    api(client, "POST", f"/api/transfer/{tr['id']}/target/receive", tgt_editor_tok, json={})
    api(client, "POST", "/api/demo/clock/advance", T["chief_zhou"]["token"], json={"days": 2})
    api(client, "POST", f"/api/transfer/{tr['id']}/target/complete-check", tgt_editor_tok,
        json={"missing_fields": [], "note": "ok"})
    api(client, "POST", f"/api/transfer/{tr['id']}/target/commitment", tgt_editor_tok,
        json={"valid_days": 3, "terms": "条件接收"})
    # 推进超过承诺期 → 自动失败
    adv = api(client, "POST", "/api/demo/clock/advance", T["chief_zhou"]["token"], json={"days": 5}).json()
    assert adv.get("swept_transfers", 0) >= 1
    src = api(client, "GET", f"/api/transfer/{tr['id']}", T["editor_chen"]["token"]).json()
    assert src["status"] == "failed" and src["needs_source_action"] is True
    # 原刊仍冻结（未自动复活，也未自动发新学术结论）
    d = api(client, "GET", "/api/editor/manuscripts/1", T["editor_chen"]["token"]).json()
    assert d["status"] == "transfer_frozen"
    # 原刊明确解冻 → 恢复办理状态
    unf = api(client, "POST", f"/api/transfer/{tr['id']}/source/unfreeze", T["editor_chen"]["token"],
              json={"reason": "承诺过期，解冻恢复原办理"}).json()
    assert unf["needs_source_action"] is False
    d = api(client, "GET", "/api/editor/manuscripts/1", T["editor_chen"]["token"]).json()
    assert d["status"] in ("reviewing", "revision_requested", "submitted", "anonymity_fix")


def test_lost_closure_receipt_blocks_activation_until_resent(client, T):
    tgt_editor_tok, tgt_chief_tok = _login_extra(client)
    r1, w_rep, l_rep = _setup_round_with_reports(client, T)
    tj = _target_journal_id(client, T)
    tr = api(client, "POST", "/api/transfer/manuscripts/1", T["linzy"]["token"], json={
        "target_journal_id": tj, "scope_body": True, "scope_identity": True, "scope_author_reports": True}).json()
    api(client, "PATCH", f"/api/transfer/{tr['id']}/consents", T["linzy"]["token"], json={"identity": True})
    tr = api(client, "POST", f"/api/transfer/{tr['id']}/submit", T["linzy"]["token"]).json()
    api(client, "POST", f"/api/transfer/{tr['id']}/target/receive", tgt_editor_tok, json={})
    api(client, "POST", "/api/demo/clock/advance", T["chief_zhou"]["token"], json={"days": 2})
    api(client, "POST", f"/api/transfer/{tr['id']}/target/complete-check", tgt_editor_tok,
        json={"missing_fields": [], "note": "ok"})
    api(client, "POST", f"/api/transfer/{tr['id']}/target/commitment", tgt_editor_tok,
        json={"valid_days": 7})
    api(client, "POST", f"/api/transfer/{tr['id']}/source/close", T["editor_chen"]["token"],
        json={"reason": "关闭", "confirm": True})

    # 模拟回执丢失：目标不能激活
    api(client, "POST", f"/api/transfer/{tr['id']}/simulate/receipt-lost", tgt_chief_tok)
    api(client, "POST", f"/api/transfer/{tr['id']}/target/activate", tgt_editor_tok, expect=409)
    # 原刊重发回执 → 可激活
    api(client, "POST", f"/api/transfer/{tr['id']}/source/resend-receipt", T["editor_chen"]["token"],
        json={"note": "回执丢失，重发"})
    act = api(client, "POST", f"/api/transfer/{tr['id']}/target/activate", tgt_editor_tok).json()
    assert act["status"] == "active"


def test_concurrent_target_change_only_one_open_transfer(client, T):
    _login_extra(client)
    _setup_round_with_reports(client, T)
    js = api(client, "GET", "/api/transfer/journals", T["linzy"]["token"]).json()["journals"]
    tj = [j for j in js if j["code"] == "DPS"][0]["id"]
    tokens = T["linzy"]["token"]

    results = {}

    def worker(idx):
        results[idx] = api(client, "POST", "/api/transfer/manuscripts/1", tokens, json={
            "target_journal_id": tj, "scope_body": True}, expect=None).status_code

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    codes = sorted(results.values())
    # 一个 200，一个 409（唯一在办约束）
    assert 200 in codes and 409 in codes, codes
    db = SessionLocal()
    try:
        open_trs = db.query(TransferRequest).filter(
            TransferRequest.work_ref == "W-J2026-001",
            TransferRequest.status.in_(("draft", "frozen", "target_checking", "commitment", "awaiting_activation")),
        ).all()
        assert len(open_trs) <= 1
    finally:
        db.close()


def test_duplicate_package_is_idempotent(client, T):
    tgt_editor_tok, _ = _login_extra(client)
    _setup_round_with_reports(client, T)
    tj = _target_journal_id(client, T)
    tr = api(client, "POST", "/api/transfer/manuscripts/1", T["linzy"]["token"], json={
        "target_journal_id": tj, "scope_body": True, "scope_author_reports": False}).json()
    tr = api(client, "POST", f"/api/transfer/{tr['id']}/submit", T["linzy"]["token"]).json()
    api(client, "POST", f"/api/transfer/{tr['id']}/target/receive", tgt_editor_tok, json={})
    # 重复送达：幂等，不新建核查任务、不重复计报告
    before = api(client, "GET", f"/api/transfer/{tr['id']}", tgt_editor_tok).json()
    dup = api(client, "POST", f"/api/transfer/{tr['id']}/target/receive", tgt_editor_tok,
              json={"duplicate": True}).json()
    assert dup["status"] == before["status"] == "target_checking"
    assert len([c for c in dup["checks"] if c["kind"] == "target_material"]) == 1
    assert any(r["kind"] == "duplicate_delivery" for r in dup["receipts"])


def test_author_cancel_retains_check_records_and_source_unfreeze(client, T):
    tgt_editor_tok, _ = _login_extra(client)
    _setup_round_with_reports(client, T)
    tj = _target_journal_id(client, T)
    tr = api(client, "POST", "/api/transfer/manuscripts/1", T["linzy"]["token"], json={
        "target_journal_id": tj, "scope_body": True}).json()
    tr = api(client, "POST", f"/api/transfer/{tr['id']}/submit", T["linzy"]["token"]).json()
    api(client, "POST", f"/api/transfer/{tr['id']}/target/receive", tgt_editor_tok, json={})
    # 第 1 日撤销转投：预接收已做核查，保留为未采用记录，不能声称零成本
    cancelled = api(client, "POST", f"/api/transfer/{tr['id']}/cancel", T["linzy"]["token"],
                    json={"reason": "作者改变主意"}).json()
    assert cancelled["status"] == "cancelled"
    target_checks = [c for c in cancelled["checks"] if c["kind"] == "target_material"]
    assert target_checks and target_checks[0]["outcome"] == "retained_unused"
    # 原刊需明确解冻
    unf = api(client, "POST", f"/api/transfer/{tr['id']}/source/unfreeze", T["editor_chen"]["token"],
              json={"reason": "作者中止，解冻"}).json()
    assert unf["needs_source_action"] is False


def test_loop_forbidden_target_cannot_be_prior_journal(client, T):
    tgt_editor_tok, _ = _login_extra(client)
    _setup_round_with_reports(client, T)
    js = api(client, "GET", "/api/transfer/journals", T["linzy"]["token"]).json()["journals"]
    tj = [j for j in js if j["code"] == "DPS"][0]["id"]
    # 先向 DPS 发起并提交（形成 frozen 记录）
    tr = api(client, "POST", "/api/transfer/manuscripts/1", T["linzy"]["token"],
             json={"target_journal_id": tj, "scope_body": True}).json()
    api(client, "POST", f"/api/transfer/{tr['id']}/submit", T["linzy"]["token"])
    # 再尝试以原刊（TQ）为目标：属于作品曾归属刊物 → 回环，拒绝
    tq_id = [j for j in js if j["code"] == "TQ"][0]["id"]
    # 需先中止当前 frozen，才能新建；但回环校验应直接命中
    api(client, "POST", f"/api/transfer/{tr['id']}/cancel", T["linzy"]["token"], json={"reason": "准备回投"})
    api(client, "POST", "/api/transfer/manuscripts/1", T["linzy"]["token"],
        json={"target_journal_id": tq_id, "scope_body": True}, expect=409)


def test_chief_overview_shows_both_sides_and_no_confidential(client, T):
    tgt_editor_tok, tgt_chief_tok = _login_extra(client)
    _setup_round_with_reports(client, T)
    tj = _target_journal_id(client, T)
    tr = api(client, "POST", "/api/transfer/manuscripts/1", T["linzy"]["token"], json={
        "target_journal_id": tj, "scope_body": True, "scope_identity": True, "scope_author_reports": True}).json()
    api(client, "POST", f"/api/transfer/{tr['id']}/submit", T["linzy"]["token"])
    api(client, "POST", f"/api/transfer/{tr['id']}/target/receive", tgt_editor_tok, json={})
    ov = api(client, "GET", "/api/transfer/chief/overview", tgt_chief_tok).json()["transfers"]
    assert ov and ov[0]["id"] == tr["id"]
    assert ov[0]["my_role"] == "chief"
    assert "source_editor_view" in ov[0]
    assert ov[0]["package_summary"]["confidential_included"] is False
    # 主编总览的目标材料包不含给编辑的保密标记
    assert "W_CONF_SECRET_MARK" not in (ov[0]["package"]["body"] or "")
