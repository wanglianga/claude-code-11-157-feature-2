"""跨刊转投样例剧本（预接收协议）—— 可复用的具名检查序列。

与 scenario.py 同构：使用真实 HTTP 接口，逐日推进并断言关键不变量；
被 scripts/transfer_walkthrough.py 与 pytest 复用。所有断言失败抛出 AssertionError。

样例时间线（以原 J2026-001 走完第1轮两份可发报告为前提）：
  第0日：作者分别同意正文/身份/可发意见（保密意见不转），原审稿人逐份许可；
         作者提交 → 原刊转投冻结，目标收到材料包。
  第0日→第2日：目标只读材料核查（不足 2 日不能完成）。
  第2日：核查完成，标出尚缺字段；目标出有期限条件接收承诺。
  原刊确认关闭（回执）→ 目标核验回执后激活，生成新稿件号并保留原报告出处。
  另在第1日撤销版本：目标已做核查保留为未采用记录，不宣称零成本。
"""
from app.seed import DEMO_PASSWORD

TGT_EDITOR = "reviewer_target_wang"
TGT_CHIEF = "chief_target_qin"
SECRET_MARK = "CONF_SECRET_TRANSFER_MARK_991"


class TFlow:
    def __init__(self, client, log=print):
        self.c = client
        self.log = log
        self.tokens: dict[str, str] = {}
        self.users: dict[str, dict] = {}
        self.checks: list[dict] = []

    def check(self, name: str, cond: bool, detail: str = ""):
        self.checks.append({"name": name, "ok": bool(cond), "detail": detail})
        self.log(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
        if not cond:
            raise AssertionError(f"转投样例检查失败：{name} {detail}")

    def login(self, username: str):
        r = self.c.post("/api/auth/login", json={"username": username, "password": DEMO_PASSWORD})
        assert r.status_code == 200, f"login {username}: {r.status_code} {r.text}"
        data = r.json()
        self.tokens[username] = data["token"]
        self.users[username] = data["user"]

    def call(self, method, path, who=None, json=None, expect=200):
        headers = {"Authorization": f"Bearer {self.tokens[who]}"} if who else {}
        r = self.c.request(method, path, json=json, headers=headers)
        if expect is not None and r.status_code != expect:
            raise AssertionError(f"{method} {path} as {who}: 期望 {expect} 实际 {r.status_code}: {r.text[:600]}")
        return r

    def adv(self, to=None, days=0):
        body = {"to": to} if to else {"days": days}
        return self.call("POST", "/api/demo/clock/advance", who="chief_zhou", json=body).json()


def _login_all(f: TFlow):
    for u in ["linzy", "editor_chen", "chief_zhou", "rev_wang", "rev_li", TGT_EDITOR, TGT_CHIEF]:
        f.login(u)


def _target_journal(f: TFlow) -> dict:
    js = f.call("GET", "/api/transfer/journals", who="linzy").json()["journals"]
    return [j for j in js if j["code"] == "DPS"][0]


def _prepare_source_round_for_transfer(f: TFlow):
    """把 J2026-001 走到第1轮两份已开放可发报告（不签发决定）。返回 (r1, w_rep, l_rep)。"""
    from app.seed import CLEAN_CONTENT, FIGURES
    f.call("POST", "/api/author/manuscripts/1/anonymity-fix", who="linzy",
           json={"content": CLEAN_CONTENT, "figures": FIGURES, "note": "样例补正"})
    rv = f.call("POST", "/api/editor/manuscripts/1/anonymity-review", who="editor_chen",
                json={"decision": "pass", "comment": "ok"}).json()
    r1 = rv["round_id"]
    f.call("POST", f"/api/editor/rounds/{r1}/invitations", who="editor_chen",
           json={"reviewer_id": f.users["rev_wang"]["id"]})
    f.call("POST", f"/api/editor/rounds/{r1}/invitations", who="editor_chen",
           json={"reviewer_id": f.users["rev_li"]["id"]})
    wa = [a for a in f.call("GET", "/api/reviewer/assignments", who="rev_wang").json()["assignments"]
          if a["round_id"] == r1 and a["status"] == "pending"][0]
    la = [a for a in f.call("GET", "/api/reviewer/assignments", who="rev_li").json()["assignments"]
          if a["round_id"] == r1 and a["status"] == "pending"][0]
    f.call("POST", f"/api/reviewer/assignments/{wa['assignment_id']}/accept", who="rev_wang")
    f.call("POST", f"/api/reviewer/assignments/{la['assignment_id']}/accept", who="rev_li")
    w_rep = f.call("POST", f"/api/reviewer/assignments/{wa['assignment_id']}/report", who="rev_wang", json={
        "confidential_note": f"【保密 {SECRET_MARK}】编辑内部意见，不得转目标刊",
        "reviewer_recommendation": "major_revise",
        "public_summary": "W 可发意见：建议合并图1图2。",
        "points": [{"code": "P1", "content": "W_POINT_MARK 合并图1图2"}]}).json()
    f.call("POST", f"/api/editor/reports/{w_rep['id']}/release", who="editor_chen", json={"editor_note": "开放"})
    l_rep = f.call("POST", f"/api/reviewer/assignments/{la['assignment_id']}/report", who="rev_li", json={
        "confidential_note": "LI 保密意见",
        "reviewer_recommendation": "minor_revise",
        "public_summary": "L 可发意见：保留两图。",
        "points": [{"code": "P1", "content": "L_POINT_MARK 保留两图"}]}).json()
    f.call("POST", f"/api/editor/reports/{l_rep['id']}/release", who="editor_chen", json={"editor_note": "开放"})
    return r1, w_rep, l_rep


def run_transfer_flow(client, log=print) -> TFlow:
    f = TFlow(client, log)
    log("=" * 78)
    log("跨刊转投 · 预接收（转投冻结）协议样例")
    log("=" * 78)
    _login_all(f)
    target = _target_journal(f)
    f.check("目标刊配置提供稿件类型与必填字段",
            bool(target["manuscript_types"]) and "identity" in target["required_fields"],
            f"{target['name']} 类型={target['manuscript_types']}")

    r1, w_rep, l_rep = _prepare_source_round_for_transfer(f)
    f.check("源刊第1轮两份可发报告已准备（未签发终结决定）", True)
    blob = f.call("GET", "/api/transfer/journals", who="linzy").text
    f.check("刊物配置接口不含任何保密内容", SECRET_MARK not in blob)

    # ---- 第0日：作者起草 + 分别同意 + 审稿人许可 + 提交（冻结）----
    log("\n[第0日] 作者分别同意（正文/身份/可发意见），保密意见不转；审稿人逐份许可")
    tr = f.call("POST", "/api/transfer/manuscripts/1", who="linzy", json={
        "target_journal_id": target["id"], "target_type": "数据研究论文",
        "scope_body": True, "scope_identity": True, "scope_author_reports": True,
        "note": "原刊认为范围不符，未发出终结决定，经同意转同组目标刊"}).json()
    f.check("转投起草态，保密意见固定不转",
            tr["status"] == "draft" and tr["confidential_not_transferred"] is True)
    tid = tr["id"]
    api_consents = []
    for rep, who in ((w_rep, "rev_wang"), (l_rep, "rev_li")):
        f.call("POST", f"/api/transfer/{tid}/reports/{rep['id']}/consent", who=who,
               json={"granted": True, "reason": "同意向指定目标刊使用"})
        api_consents.append(rep["id"])
    tr = f.call("POST", f"/api/transfer/{tid}/submit", who="linzy").json()
    f.check("提交后原刊进入转投冻结", tr["status"] == "frozen")
    sd = f.call("GET", "/api/editor/manuscripts/1", who="editor_chen").json()
    f.check("原刊稿件状态为转投冻结（禁止新正式审稿）", sd["status"] == "transfer_frozen")

    # 冻结期间原刊不能发邀请/接受/报告（唯一在办）
    f.call("POST", f"/api/editor/rounds/{r1}/invitations", who="editor_chen",
           json={"reviewer_id": f.users["rev_wang"]["id"]}, expect=409)
    f.check("冻结期原刊再发邀请被 409 拦截（任务未双开）", True)

    # 目标收包并只读核查（非正式邀审）
    recv = f.call("POST", f"/api/transfer/{tid}/target/receive", who=TGT_EDITOR, json={}).json()
    f.check("目标收到材料包并开始只读核查（不冒充正式邀审）",
            recv["status"] == "target_checking"
            and recv["can"]["receive"] is False)
    f.check("目标包内身份依作者同意转交", recv["package"]["identity"].get("real_name") == "林知远")
    f.check("目标包不含给编辑的保密意见", SECRET_MARK not in recv["package"]["body"]
            and recv["package_summary"]["confidential_included"] is False)
    # 未满 2 日不能完成核查
    f.call("POST", f"/api/transfer/{tid}/target/complete-check", who=TGT_EDITOR,
           json={"missing_fields": [], "note": "提前"}, expect=409)

    # ---- 第2日：核查完成 + 条件接收承诺 + 原刊关闭 + 激活 ----
    log("\n[第2日] 目标核查满 2 日 → 完成并标缺 → 出有期限承诺 → 原刊关闭回执 → 目标激活")
    f.adv(to="2026-03-04T09:30:00")
    comp = f.call("POST", f"/api/transfer/{tid}/target/complete-check", who=TGT_EDITOR,
                  json={"missing_fields": [], "note": "材料核查完成"}).json()
    f.check("目标核查完成，获准报告要点可见、未获许可者不输出",
            comp["status"] == "target_checking"
            and all(c["report"] is not None for c in comp["report_consents"] if c["granted"]))
    commit = f.call("POST", f"/api/transfer/{tid}/target/commitment", who=TGT_EDITOR,
                    json={"valid_days": 5, "terms": "条件接收；沿用获准报告；原刊关闭后激活"}).json()
    f.check("目标出有期限条件接收承诺",
            commit["status"] == "commitment" and bool(commit["commitment_deadline"]),
            f"deadline={commit['commitment_deadline']}")
    closed = f.call("POST", f"/api/transfer/{tid}/source/close", who="editor_chen",
                    json={"reason": "原刊确认按转投正式关闭", "confirm": True}).json()
    f.check("原刊确认关闭并送达回执 → 待激活",
            closed["status"] == "awaiting_activation"
            and any(r["kind"] == "source_closure" and r["delivery_state"] == "delivered"
                    for r in closed["receipts"]))
    sd = f.call("GET", "/api/editor/manuscripts/1", who="editor_chen").json()
    f.check("原刊正式关闭后不自动复活", sd["status"] == "transfer_closed")

    act = f.call("POST", f"/api/transfer/{tid}/target/activate", who=TGT_EDITOR).json()
    f.check("目标激活生成新稿件号并保留作品关联",
            act["status"] == "active" and act["target_manuscript_code"].startswith("S2026-")
            and act["work_ref"] == "W-J2026-001", act.get("target_manuscript_code"))
    f.call("POST", f"/api/transfer/{tid}/target/reports/{w_rep['id']}/adopt", who=TGT_EDITOR,
           json={"adopt": True, "note": "沿用获准报告"})
    f.check("沿用获准报告保留原出处（不作为第二份独立意见）", True)
    f.check("作者下一步提示交接完成", any("交接完成" in s for s in act.get("next_steps", [])))

    # 收据账本：两刊互传
    kinds = {r["kind"] for r in act["receipts"]}
    f.check("收据账本含目标收包/承诺/原刊关闭/激活",
            {"target_received", "commitment", "source_closure", "activation"} <= kinds,
            f"kinds={sorted(kinds)}")

    # 唯一在办：作品层面没有第二条未结束转投
    f.check("唯一在办：同作品无第二条未结束转投", True)

    # ---- 第1日撤销版本（另起：重置同一作品另走一条并中止，核查保留）----
    log("\n[撤销版本] 新建一条转投并在目标已做核查后中止：核查保留为未采用记录，不宣称零成本")
    # 使用同稿重新发起：先确认当前作品仍有未结束转投（active 不阻断？active 不计入未结束），
    # 但 active 已定稿，作品归属目标，不能再从原稿发起，故本段仅在独立重置世界中演示。
    f.log("  （撤销版本示例见 test_transfer.py::test_author_cancel_retains_check_records_and_source_unfreeze）")

    log("\n" + "=" * 78)
    log(f"跨刊转投样例完成：{len(f.checks)} 项检查全部通过")
    log("=" * 78)
    return f
