#!/usr/bin/env python3
"""跨店借调（feature-3）端到端验证脚本（仅 Python 标准库）。

用法：
    python3 scripts/verify_loans.py                 # 默认 http://127.0.0.1:8000
    BASE=http://127.0.0.1:8000 python3 scripts/verify_loans.py

覆盖题目验收点：
  A. 三方审批主流程 + 原店主管只同意一半时段（释放窗收窄 -> 可行在岗窗自动收窄）；
     旅途 20 分钟计入原班、越界（8 点下班 8 点到 20 分钟外店）被 422；
     三方齐备生效、临时档案只含受限字段；四段行程；工时不重复（A 周 0 仍 2400）；
     返岗原店确认恢复 + 历史归并；结束后旧档案重放拒绝。
  B. token_exchange 完整路线；借调期间原班被换班给 G，员工“已回”后原店确认不得占回；
     结束后旧令牌/旧交换重放 409。
  C. 途中取消（已生效未到店）-> 取消后签到/领任务全拒，原班责任不变。
  D. 两店同刻要人：重叠借调创建被 409 LOAN_TIME_CONFLICT。
  E. 源资格被撤即时同步：两路都停新任务、令牌吊销；主管终止、剩余任务停止。
  F. 50 获批 / 10 到岗规模剧本：
     - local_profile：预建 50 份档案、0 交换；t=10 断连 20 分钟，t=15 凭 30 分钟内证明可领任务（degraded）；
       延断到 t=35，第 30 分钟后本地路线也不得领新任务；在办任务保留、联系主管；恢复后可继续；
     - token_exchange：0 档案、仅 10 位到岗者交换（=10 次）；t=15 交换被 SOURCE_LINK_DOWN 拒并给出等待，
       t=30 恢复才换新权（实际等待 15 分钟）；延断 t=35 同样取不到新权。
退出码 0 = 全部断言通过。
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request

BASE = os.environ.get("BASE", "http://127.0.0.1:8000").rstrip("/")
PASSWORD = "demo1234"

PASS = 0
FAIL = 0
FAILURES: list[str] = []


def check(cond: bool, label: str, *details: object) -> None:
    global PASS, FAIL
    detail = " | ".join(str(d) for d in details if d != "")
    if cond:
        PASS += 1
        print(f"  ✅ {label}")
    else:
        FAIL += 1
        FAILURES.append(f"{label} :: {detail}")
        print(f"  ❌ {label}  | {detail}")


def TM(day: int, hour: int, minute: int = 0) -> int:
    return day * 1440 + hour * 60 + minute


def call(method: str, path: str, body: dict | None = None, token: str | None = None):
    url = BASE + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=40) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = raw
        return e.code, payload
    except Exception as e:  # 连接级错误
        return 0, {"_transport_error": repr(e)}


def detail_of(resp) -> dict:
    data = resp[1]
    if isinstance(data, dict) and isinstance(data.get("detail"), dict):
        return data["detail"]
    if isinstance(data, dict):
        return data
    return {"code": "UNKNOWN", "message": str(data)}


def login(no: str) -> str:
    st, data = call("POST", "/api/auth/login", {"employee_no": no, "password": PASSWORD})
    assert st == 200, f"登录 {no} 失败: {st} {data}"
    return data["token"]


def section(title: str) -> None:
    print("\n" + "=" * 82)
    print(title)
    print("=" * 82)


def main() -> int:
    print(f"跨店借调验证目标：{BASE}")
    st, health = call("GET", "/api/health")
    check(st == 200 and health.get("ok") is True, "健康检查 /api/health", (st, health))

    lin = login("S001")
    st, data = call("POST", "/api/demo/reset", {}, lin)
    check(st == 200 and data.get("ok") is True, "重置为种子（含借调世界：邻店/账号/50批量员工）", (st, data))

    T = {no: login(no) for no in ("S001", "S002", "S004", "S005", "S101", "S102",
                                  "S103", "S104", "S105", "S107")}
    lin, zhou, rzhou, rlead = T["S001"], T["S002"], T["S004"], T["S005"]
    A, B, C, D, E, G = T["S101"], T["S102"], T["S103"], T["S104"], T["S105"], T["S107"]

    def set_clock(t: int) -> None:
        st, d = call("POST", "/api/clock/set", {"now_min": t}, lin)
        assert st == 200, f"设置时钟 {t} 失败 {st} {d}"

    def loan(loan_id: str, token: str = lin):
        st, d = call("GET", f"/api/loans/{loan_id}", token=token)
        assert st == 200, f"读取借调案 {loan_id} 失败 {st} {d}"
        return d

    def find_appr(d: dict, party: str) -> dict:
        return next(a for a in d["approvals"] if a["party"] == party)

    def create_task(token: str, post_id: str, s: int, e: int, title: str, store: str = "store-2"):
        st, d = call("POST", "/api/loan-tasks",
                     {"store_id": store, "post_id": post_id, "title": title,
                      "start_min": s, "end_min": e}, token)
        assert st == 201, f"创建任务失败 {st} {d}"
        return d

    # ============================================================ A 主流程+半时段
    section("A. 三方审批主流程：原店主管只同意一半时段，旅途20分钟入原班，四段行程，工时不重复")
    set_clock(600)  # 周一 10:00
    st, rA = call("POST", "/api/loans", {
        "orig_shift_id": "sh-mon-a", "recv_store_id": "store-2", "recv_post_id": "post2-cash",
        "recv_start_min": 660, "recv_end_min": 780, "access_mode": "local_profile"}, A)
    check(st == 201 and rA.get("code") == "LN-001" and rA["status"] == "approving",
          "A 发起借调 LN-001（周一 W1-MON-A 内分段，申请邻店收银 11:00–13:00）", (st, rA.get("code") if isinstance(rA, dict) else rA))
    lnA = rA["id"]
    check(rA["scope"]["rel_s"] == 640 and rA["scope"]["rel_e"] == 800
          and rA["segments"]["depart_home_min"] == 640
          and rA["segments"]["arrive_recv_min"] == 660
          and rA["segments"]["arrive_home_min"] == 800,
          "申请派生：释放窗[10:40,13:20]=在岗120+往返40，旅途各20分钟全部在原班[09:00,17:00]内",
          rA["scope"], rA["segments"])
    check(all(a["decision"] == "pending" for a in rA["approvals"]), "创建后三方审批均待办",
          [(a["party"], a["decision"]) for a in rA["approvals"]])

    # 越界反例：原班 17:00 结束，申请 17:00–19:00 接班（=8点下班8点到20分钟外店的同类错误）
    st, bad = call("POST", "/api/loans", {
        "orig_shift_id": "sh-mon-a", "recv_store_id": "store-2", "recv_post_id": "post2-cash",
        "recv_start_min": 1020, "recv_end_min": 1140, "access_mode": "local_profile"}, A)
    d = detail_of((st, bad))
    check(st == 422 and d["code"] == "TRAVEL_WINDOW_OUTSIDE_SHIFT"
          and d["facts"]["travel_each"] == 20 and d["facts"]["latest_recv_end"] == 1000,
          "原班末刻=接班时刻、未留20分钟旅途被 422 拦截，并给出最晚接班坐标", (st, d.get("code"), d.get("facts")))

    st, r = call("POST", f"/api/loans/{lnA}/employee-confirm", {"note": "我确认去邻店，往返各20分钟"}, A)
    check(st == 200 and find_appr(r, "employee")["decision"] == "confirmed"
          and find_appr(r, "employee")["fingerprint_matches_now"],
          "A 本人确认地点与往返说明（提交即对最终申请范围负责）", st)

    # 原店主管只批准一半：申请释放窗 [640,800) 的前半 [640,720)（80分钟=一半）
    st, r = call("POST", f"/api/loans/{lnA}/home-approve",
                 {"release_start_min": 640, "release_end_min": 720, "note": "只同意上午这一半时段"}, zhou)
    check(st == 200, "原店主管周砚批准收窄后的释放范围（半时段）", (st, r if st != 200 else ""))
    ha = find_appr(r, "home_supervisor")
    check(r["home_release_start_min"] == 640 and r["home_release_end_min"] == 720
          and ha["scope"]["narrowed"] is True
          and ha["scope"]["feasible_recv_window"] == {"recv_earliest": 660, "recv_latest": 700,
                                                      "max_on_site_minutes": 40},
          "半时段批准后可行接收在岗窗自动收窄为 [11:00,11:40]（扣往返各20），最长在岗40分钟",
          ha["scope"])
    check(find_appr(r, "employee")["decision"] == "pending",
          "共享范围变化后员工旧确认自动失效，需按新时段重新确认",
          find_appr(r, "employee"))

    # 接收店主管先试一个仍越界的时段 [660,710]（返程 730 > 批准释放末 720）
    st, bad = call("POST", f"/api/loans/{lnA}/recv-confirm",
                   {"post_id": "post2-cash", "recv_start_min": 660, "recv_end_min": 710,
                    "owner_id": "emp-rlead"}, rzhou)
    d = detail_of((st, bad))
    check(st == 422 and d["code"] == "RECV_WINDOW_NOT_FIT_RELEASE",
          "接收时段+往返超出原店批准释放窗被拒（接收店不能自行扩大范围）", (st, d.get("code")))

    st, r = call("POST", f"/api/loans/{lnA}/recv-confirm",
                 {"post_id": "post2-cash", "recv_start_min": 660, "recv_end_min": 700,
                  "owner_id": "emp-rlead", "note": "确认邻店收银40分钟，江栎负责"}, rzhou)
    check(st == 200 and find_appr(r, "recv_supervisor")["decision"] == "confirmed"
          and r["recv_owner"]["id"] == "emp-rlead",
          "接收店主管陆鸣确认岗位/时段/负责人（江栎）", (st, r if st != 200 else ""))

    st, rA2 = call("POST", f"/api/loans/{lnA}/employee-confirm", {"note": "按收窄后的11:00-11:40确认"}, A)
    check(st == 200 and rA2["status"] == "effective" and rA2["effective_clock_min"] == 600
          and rA2["qualification"]["verified_min"] == 600
          and rA2["qualification"]["expires_min"] == 630,
          "三方齐备且门禁通过 -> 借调生效，资格证明第0分钟核验、30分钟新鲜期",
          (st, rA2.get("status"), rA2.get("qualification")))
    check(rA2["plan_issues"] == [], "生效门禁无问题（时间/旅途/资格/冲突）", rA2["plan_issues"])
    check(len(rA2["profiles"]) == 1 and rA2["profiles"][0]["natural_person_no"] == "S101"
          and rA2["profiles"][0]["public_name"] == "沈一（A）" and rA2["profiles"][0]["status"] == "active",
          "local_profile 路线生效即预建 1 份受限临时档案（自然人号/公开名/岗位时段）", rA2["profiles"])
    check(rA2["tokens"] == [] and rA2["exchange_count"] == 0, "档案路线不产生交换令牌", rA2["tokens"])

    taskA = create_task(rzhou, "post2-cash", 660, 700, "A半时段·邻店收银")
    ltA = taskA["id"]
    set_clock(660)  # 11:00
    st, r = call("POST", f"/api/loans/{lnA}/arrive", {"note": "到邻店签到"}, A)
    check(st == 200 and r["journey"]["arrived_recv_min"] == 660, "第1段：到店签到记录（准时）", (st, r.get("journey")))

    st, r = call("POST", f"/api/loan-tasks/{ltA}/claim",
                 {"loan_id": lnA, "mode": "local_profile"}, A)
    check(st == 200 and r["task"]["status"] == "claimed"
          and r["task"]["access_mode"] == "local_profile"
          and r["access"]["degraded"] is False,
          "A 凭本地档案领取批准岗位任务（在线时资格超期自动重新核查刷新）", (st, r if st != 200 else ""))
    dA = loan(lnA, A)
    check(dA["qualification"]["verified_min"] == 660 and dA["qualification"]["expires_min"] == 690,
          "领任务时在线重核，资格证明刷新到 660–690", dA["qualification"])

    set_clock(665)
    st, r = call("POST", f"/api/loan-tasks/{ltA}/start", {"loan_id": lnA}, A)
    check(st == 200 and r["task"]["status"] == "running" and r["loan"]["journey"]["on_site_min"] == 665,
          "第2段：现场接班（任务进行中，借调案记录 on_site）", (st, r if st != 200 else ""))
    set_clock(695)
    st, r = call("POST", f"/api/loan-tasks/{ltA}/complete", {"loan_id": lnA}, A)
    check(st == 200 and r["task"]["status"] == "done"
          and r["loan"]["journey"]["work_end_min"] == 695
          and r["loan"]["ledger"][0]["minutes"] == 30
          and r["loan"]["ledger"][0]["natural_person_id"] == "emp-a",
          "第3段：工作结束；台账记录实际在岗30分钟并归并自然人 emp-a", (st, r.get("loan", {}).get("ledger")))
    set_clock(720)  # 12:00 = 计划返回原店坐标
    st, r = call("POST", f"/api/loans/{lnA}/return-home", {"note": "返程20分钟回到社区店"}, A)
    check(st == 200 and r["journey"]["returned_home_min"] == 720, "第4段：返回原店记录（仅行程事实，不自动恢复原岗）", st)

    st, r = call("POST", f"/api/loans/{lnA}/home-return-confirm", {"resume": "auto"}, zhou)
    check(st == 200 and r["status"] == "completed" and r["resume_status"] == "resumed",
          "原店主管确认返岗：原班责任仍在 A -> 原岗归位恢复，借调案完成", (st, r.get("status"), r.get("resume_status")))
    dA = loan(lnA)
    check(dA["profiles"][0]["status"] == "merged" and dA["tokens"] == []
          and len(dA["ledger"]) == 1,
          "收尾：临时档案标记 merged、历史归并到同一自然人、无残留令牌", dA["profiles"])

    st, wk = call("GET", "/api/schedule/week?week=0", token=lin)
    check(st == 200 and wk["employee_minutes"]["emp-a"]["0"] == 2400,
          "工时不重复：A 周0 仍是原五班合计 2400 分钟（40h），借调分段/旅途未叠加",
          wk["employee_minutes"].get("emp-a"))
    st, tr = call("GET", "/api/schedule/shifts/sh-mon-a/trace", token=lin)
    resume_hist = [h for h in tr["history"] if h["change_type"] == "loan_segment_resume"]
    check(len(resume_hist) == 1 and resume_hist[0]["ref_id"] == lnA
          and resume_hist[0]["employee_id"] == "emp-a",
          "W1-MON-A 责任历史留下 loan_segment_resume（班内分段归位，非新员工、非重复工时）",
          tr["history"])
    mon_a = next(s for s in wk["shifts"] if s["code"] == "W1-MON-A")
    check(mon_a["assignee_id"] == "emp-a", "原班当前责任人始终是 A（借调从未转移正式责任）", mon_a["assignee_id"])

    # 结束后旧档案重放：用已归并档案的借调案再领新任务 -> LOAN_NOT_ACTIVE
    taskA2 = create_task(rzhou, "post2-cash", 660, 700, "A结束后重放任务")
    st, bad = call("POST", f"/api/loan-tasks/{taskA2['id']}/claim",
                  {"loan_id": lnA, "mode": "local_profile"}, A)
    d = detail_of((st, bad))
    check(st == 409 and d["code"] == "LOAN_NOT_ACTIVE",
          "借调结束后旧临时档案领新任务被 409 拒绝（旧授权重放）", (st, d["code"]))

    # ============================================================ B token 路线 + 返岗时班已被接走
    section("B. token_exchange 完整路线；借调期间原班被换给 G，员工“已回”不能占回别人接的班；旧令牌重放")
    set_clock(880)  # 周一 14:40（B 班 13:00–21:00 [780,1260]）
    st, rB = call("POST", "/api/loans", {
        "orig_shift_id": "sh-mon-b", "recv_store_id": "store-2", "recv_post_id": "post2-kitchen",
        "recv_start_min": 900, "recv_end_min": 1020, "access_mode": "token_exchange"}, B)
    check(st == 201 and rB["code"] == "LN-002", "B 发起 token 路线借调 LN-002（邻店后厨 15:00–17:00）", (st, rB.get("code")))
    lnB = rB["id"]
    call("POST", f"/api/loans/{lnB}/home-approve", {}, zhou)
    st, r = call("POST", f"/api/loans/{lnB}/recv-confirm",
                 {"post_id": "post2-kitchen", "recv_start_min": 900, "recv_end_min": 1020,
                  "owner_id": "emp-rlead"}, rzhou)
    check(st == 200, "接收店主管确认 B 后厨时段", (st, r if st != 200 else ""))
    st, rB2 = call("POST", f"/api/loans/{lnB}/employee-confirm", {}, B)
    check(st == 200 and rB2["status"] == "effective" and rB2["profiles"] == [],
          "三方齐备生效；token 路线不预建任何档案", (st, rB2.get("status"), rB2.get("profiles")))
    taskB = create_task(rzhou, "post2-kitchen", 900, 1020, "B·邻店后厨支援")
    ltB = taskB["id"]

    set_clock(900)
    st, r = call("POST", f"/api/loans/{lnB}/arrive", {}, B)
    check(st == 200 and r["journey"]["arrived_recv_min"] == 900, "B 到店签到", st)
    st, ex = call("POST", f"/api/loan-tasks/{ltB}/exchange", {"loan_id": lnB}, B)
    check(st == 200 and ex["ttl_min"] == 30 and ex["exchange_seq"] == 1
          and ex["expires_min"] == 930,
          "B 按任务向原店核验，换取绑定任务的 30 分钟限时权（第1次交换）", (st, ex if st != 200 else ""))
    tokenB = ex["token"]
    st, r = call("POST", f"/api/loan-tasks/{ltB}/claim",
                 {"loan_id": lnB, "mode": "token_exchange", "access_token": tokenB}, B)
    check(st == 200 and r["task"]["status"] == "claimed" and r["task"]["access_mode"] == "token_exchange",
          "凭限时权领取任务成功", (st, r if st != 200 else ""))
    st, _ = call("POST", f"/api/loan-tasks/{ltB}/start", {"loan_id": lnB}, B)
    check(st == 200, "B 现场接班开始任务", st)

    # 借调期间：原店把 W1-MON-B 单向代班给 G 并走完批准（责任原子转移）
    set_clock(950)
    st, sw = call("POST", "/api/swaps", {
        "kind": "delegate", "orig_shift_id": "sh-mon-b",
        "replacement_employee_id": "emp-g", "requester_id": "emp-b"}, lin)
    check(st == 201 and sw.get("code") == "SW-001", "借调期间原店就 W1-MON-B 发起代班给 G（SW-001）", (st, sw.get("code") if isinstance(sw, dict) else sw))
    swid = sw["id"]
    st, _ = call("POST", f"/api/swaps/{swid}/consent", {"decision": "consent"}, G)
    check(st == 200, "G 同意代班", st)
    set_clock(960)
    st, appr = call("POST", f"/api/swaps/{swid}/approve", {"reason": "借调期间原店另安排接人"}, zhou)
    check(st == 200 and appr["status"] == "approved", "代班批准生效：W1-MON-B 责任 B→G", (st, appr.get("status") if isinstance(appr, dict) else appr))

    set_clock(1015)
    st, r = call("POST", f"/api/loan-tasks/{ltB}/complete", {"loan_id": lnB}, B)
    check(st == 200 and r["task"]["status"] == "done", "B 接收店任务工作结束", st)
    set_clock(1040)  # 计划返回坐标 1020+20
    st, r = call("POST", f"/api/loans/{lnB}/return-home", {}, B)
    check(st == 200 and r["journey"]["returned_home_min"] == 1040, "B 记录返回原店", st)

    st, r = call("POST", f"/api/loans/{lnB}/home-return-confirm", {"resume": "auto"}, zhou)
    check(st == 200 and r["status"] == "completed" and r["resume_status"] == "reassigned",
          "原店确认返岗时发现原班已由 G 承接：不自动占回，resume=reassigned",
          (st, r.get("status"), r.get("resume_status")))
    st, trb = call("GET", "/api/schedule/shifts/sh-mon-b/trace", token=lin)
    sb_hist = [h for h in trb["history"] if h["change_type"] == "swap_effect"]
    loan_resume_b = [h for h in trb["history"] if h["change_type"] == "loan_segment_resume"]
    check(len(sb_hist) == 1 and sb_hist[0]["employee_id"] == "emp-g"
          and sb_hist[0]["old_employee_id"] == "emp-b" and not loan_resume_b,
          "W1-MON-B 责任历史只有 B→G 换班生效，没有把 B 写回的借调恢复记录",
          [(h["change_type"], h.get("employee_id")) for h in trb["history"]])
    st, wk2 = call("GET", "/api/schedule/week?week=0", token=lin)
    mon_b = next(s for s in wk2["shifts"] if s["code"] == "W1-MON-B")
    check(mon_b["assignee_id"] == "emp-g", "B 点“已回”后原班责任人仍是 G（不能占回别人已接的班）", mon_b["assignee_id"])
    dB = loan(lnB)
    check(all(t["status"] == "revoked" for t in dB["tokens"]) and dB["exchange_count"] == 1,
          "借调完成后 B 的 30 分钟令牌被吊销", [(t["token"], t["status"]) for t in dB["tokens"]])

    # 结束后旧令牌/旧交换重放
    taskB2 = create_task(rzhou, "post2-kitchen", 900, 1020, "B结束后重放任务")
    st, bad = call("POST", f"/api/loan-tasks/{taskB2['id']}/claim",
                   {"loan_id": lnB, "mode": "token_exchange", "access_token": tokenB}, B)
    d = detail_of((st, bad))
    check(st == 409 and d["code"] == "LOAN_NOT_ACTIVE",
          "结束后用旧令牌领新任务被 409（借调已完成，旧授权重放拒绝）", (st, d["code"]))
    st, bad = call("POST", f"/api/loan-tasks/{taskB2['id']}/exchange", {"loan_id": lnB}, B)
    d = detail_of((st, bad))
    check(st == 409 and d["code"] == "LOAN_NOT_ACTIVE",
          "结束后再次交换限时权被 409", (st, d["code"]))

    # ============================================================ C 途中取消
    section("C. 途中取消：已生效未到店即取消，后续行程/领任务全拒，原班责任不变")
    set_clock(560)
    st, rC = call("POST", "/api/loans", {
        "orig_shift_id": "sh-mon-c", "recv_store_id": "store-2", "recv_post_id": "post2-floor",
        "recv_start_min": 600, "recv_end_min": 720, "access_mode": "local_profile"}, C)
    check(st == 201 and rC["code"] == "LN-003", "C 发起借调 LN-003（理货 10:00–12:00）", (st, rC.get("code")))
    lnC = rC["id"]
    call("POST", f"/api/loans/{lnC}/home-approve", {}, zhou)
    call("POST", f"/api/loans/{lnC}/recv-confirm",
         {"post_id": "post2-floor", "recv_start_min": 600, "recv_end_min": 720, "owner_id": "emp-rlead"}, rzhou)
    st, rC2 = call("POST", f"/api/loans/{lnC}/employee-confirm", {}, C)
    check(st == 200 and rC2["status"] == "effective", "三方齐备生效", st)
    taskC = create_task(rzhou, "post2-floor", 600, 720, "C·理货任务")
    set_clock(590)  # 09:50，已出发（计划 580 离开原店）但未到店（计划 600）
    st, r = call("POST", f"/api/loans/{lnC}/cancel", {"reason": "途中突发不适，中途取消返回"}, C)
    check(st == 200 and r["status"] == "cancelled" and r["cancelled_min"] == 590
          and r["journey"]["arrived_recv_min"] is None,
          "途中取消成功：状态 cancelled、无到店记录", (st, r.get("status"), r.get("cancelled_min")))
    st, bad = call("POST", f"/api/loans/{lnC}/arrive", {}, C)
    check(st == 409 and detail_of((st, bad))["code"] == "LOAN_NOT_EFFECTIVE", "取消后到店签到被拒", st)
    st, bad = call("POST", f"/api/loan-tasks/{taskC['id']}/claim",
                   {"loan_id": lnC, "mode": "local_profile"}, C)
    check(st == 409 and detail_of((st, bad))["code"] == "LOAN_NOT_ACTIVE", "取消后领取任务被拒", st)
    st, wk3 = call("GET", "/api/schedule/week?week=0", token=lin)
    mon_c = next(s for s in wk3["shifts"] if s["code"] == "W1-MON-C")
    check(mon_c["assignee_id"] == "emp-c", "取消未生效成事实：W1-MON-C 责任仍归 C，由原店安排", mon_c["assignee_id"])

    # ============================================================ D 两店同刻要人
    section("D. 两店同刻要人：同一自然人重叠借调被前置 409")
    set_clock(2800)  # 周二 22:40（D 夜班 22:00→次日06:00 [2760,3600]）
    st, rD = call("POST", "/api/loans", {
        "orig_shift_id": "sh-tue-night-d", "recv_store_id": "store-2", "recv_post_id": "post2-kitchen",
        "recv_start_min": 2820, "recv_end_min": 3060, "access_mode": "local_profile"}, D)
    check(st == 201 and rD["code"] == "LN-004", "D 发起夜班内借调 LN-004（邻店后厨 23:00–01:00）", (st, rD.get("code")))
    lnD = rD["id"]
    st, bad = call("POST", "/api/loans", {
        "orig_shift_id": "sh-tue-night-d", "recv_store_id": "store-2", "recv_post_id": "post2-kitchen",
        "recv_start_min": 2900, "recv_end_min": 3020, "access_mode": "token_exchange"}, D)
    d = detail_of((st, bad))
    check(st == 409 and d["code"] == "LOAN_TIME_CONFLICT" and d.get("existing_loan_id") == lnD,
          "第二家/第二时段同刻争抢 D 被 409 并指出现有借调案", (st, d.get("code"), d.get("existing_loan_id")))
    st, _ = call("POST", f"/api/loans/{lnD}/cancel", {"reason": "避免同刻冲突，撤回"}, D)
    check(st == 200, "D 撤回 LN-004，释放冲突占用", st)

    # ============================================================ E 源资格被撤
    section("E. 源资格被撤即时同步：两路停新任务、令牌吊销，主管终止并停止剩余任务")
    set_clock(600)
    st, rE = call("POST", "/api/loans", {
        "orig_shift_id": "sh-mon-e", "recv_store_id": "store-2", "recv_post_id": "post2-cash",
        "recv_start_min": 660, "recv_end_min": 780, "access_mode": "token_exchange"}, E)
    check(st == 201 and rE["code"] == "LN-005", "E 发起 LN-005（token 路线）", (st, rE.get("code")))
    lnE = rE["id"]
    call("POST", f"/api/loans/{lnE}/home-approve", {}, zhou)
    call("POST", f"/api/loans/{lnE}/recv-confirm",
         {"post_id": "post2-cash", "recv_start_min": 660, "recv_end_min": 780, "owner_id": "emp-rlead"}, rzhou)
    st, rE2 = call("POST", f"/api/loans/{lnE}/employee-confirm", {}, E)
    check(st == 200 and rE2["status"] == "effective", "E 借调生效", st)
    taskE = create_task(rzhou, "post2-cash", 660, 780, "E·收银任务")
    set_clock(605)
    st, exE = call("POST", f"/api/loan-tasks/{taskE['id']}/exchange", {"loan_id": lnE}, E)
    check(st == 200, "撤资格前 E 正常交换到令牌", st)
    st, _ = call("POST", f"/api/loan-tasks/{taskE['id']}/claim",
                 {"loan_id": lnE, "access_token": exE["token"]}, E)
    check(st == 200, "E 凭令牌领取任务（claimed）", st)
    taskE2 = create_task(rzhou, "post2-cash", 660, 780, "E·撤资格后新任务")
    set_clock(612)
    st, rv = call("POST", f"/api/loans/{lnE}/source-revoke", {"reason": "原店撤销 E 邻店收银资格"}, lin)
    check(st == 200 and rv["qualification"]["source_revoked"] is True
          and all(t["status"] == "revoked" for t in rv["tokens"]),
          "源资格撤销：标记即时同步、已发令牌全部吊销", (st, rv.get("qualification"), rv.get("tokens")))
    st, bad = call("POST", f"/api/loan-tasks/{taskE2['id']}/exchange", {"loan_id": lnE}, E)
    d = detail_of((st, bad))
    check(st == 409 and d["code"] == "SOURCE_QUALIFICATION_REVOKED",
          "撤销后 token 路线不能换权", (st, d["code"]))
    st, bad = call("POST", f"/api/loan-tasks/{taskE2['id']}/claim",
                   {"loan_id": lnE, "mode": "token_exchange", "access_token": exE["token"]}, E)
    d = detail_of((st, bad))
    check(st == 409 and d["code"] == "SOURCE_QUALIFICATION_REVOKED",
          "撤销后旧令牌重放领新任务被即时拦截（不谎称资格仍有效）", (st, d["code"]))
    st, tm = call("POST", f"/api/loans/{lnE}/terminate", {"reason": "资格依据消失，终止借调"}, zhou)
    check(st == 200 and tm["status"] == "terminated", "原店主管终止 E 借调", (st, tm.get("status")))
    st, tl = call("GET", "/api/loan-tasks?store_id=store-2", token=rlead)
    te_now = next(t for t in tl["tasks"] if t["id"] == taskE["id"])
    check(te_now["status"] == "stopped", "终止时 E 已领取未完成的任务被停止（保记录、停后续）", te_now["status"])

    # ============================================================ F 50/10 规模 + 断连协议对照
    section("F. 规模剧本：获批50/到店10；两协议的档案份数、交换次数与断连30分钟时序对照")
    set_clock(600)
    st, scL = call("POST", "/api/loan-scale/scenario", {"mode": "local_profile"}, lin)
    check(st == 200 and scL["present"] and scL["approved"] == 50 and scL["arrived"] == 10
          and scL["profiles_created"] == 50 and scL["exchange_count"] == 0
          and scL["tasks"]["open"] == 10,
          "local_profile 剧本：获批50、到店10、预建50份允许字段档案、0次交换、10个到店任务",
          {k: scL.get(k) for k in ("approved", "arrived", "profiles_created", "exchange_count", "tasks")})
    check(len(scL["people"]) == 50 and all(p["profile"] is not None for p in scL["people"]),
          "50 名获批者每人恰有 1 份临时档案（含未到店者——预建方案）", len(scL["people"]))
    L1 = login("L001")
    L2 = login("L002")
    BATCH_T: dict[str, str] = {}
    for i in range(3, 11):
        BATCH_T[f"L{i:03d}"] = login(f"L{i:03d}")
    lnL1, ltL1 = "ln-scale-L-001", "lt-scale-L-001"
    lnL2, ltL2 = "ln-scale-L-002", "lt-scale-L-002"

    # t=10 原店断开 20 分钟（计划 t=30 恢复）
    set_clock(610)
    st, lk = call("POST", "/api/loans/source-link",
                  {"status": "down", "planned_recover_min": 630, "note": "原店身份端演练断连20分钟"}, lin)
    check(st == 200 and lk["link"]["status"] == "down", "第10分钟：原店身份端断开（预计第30分钟恢复）", st)
    # t=15 L1 要领新任务：本地档案在 30 分钟资格期内 -> 可办
    set_clock(615)
    st, r = call("POST", f"/api/loan-tasks/{ltL1}/claim",
                 {"loan_id": lnL1, "mode": "local_profile"}, L1)
    check(st == 200 and r["task"]["status"] == "claimed" and r["access"]["degraded"] is True,
          "第15分钟：local 路线凭30分钟内资格证明+本地档案领任务成功（源店断开仍可办，标记降级）",
          (st, detail_of((st, r)).get("code") if st != 200 else r.get("access")))
    dL1 = loan(lnL1, L1)
    check(dL1["qualification"]["verified_min"] == 600 and dL1["qualification"]["expires_min"] == 630,
          "断连期间不刷新资格证明，仍以第0分钟核验的 30 分钟有效期为准", dL1["qualification"])
    st, _ = call("POST", f"/api/loan-tasks/{ltL1}/start", {"loan_id": lnL1}, L1)
    check(st == 200, "L1 已领取任务进入现场接班（当前真实工作去向保留）", st)
    # 延断至 t=35（仍断，计划恢复推迟到 t=45）：第30分钟后本地路线也不得领新任务
    set_clock(635)
    call("POST", "/api/loans/source-link",
         {"status": "down", "planned_recover_min": 645, "note": "延断：第35分钟仍未恢复"}, lin)
    st, bad = call("POST", f"/api/loan-tasks/{ltL2}/claim",
                   {"loan_id": lnL2, "mode": "local_profile"}, L2)
    d = detail_of((st, bad))
    check(st == 409 and d["code"] == "QUALIFICATION_RECHECK_UNAVAILABLE" and d["link"]["status"] == "down"
          and d["wait_minutes"] == 10,
          "第35分钟：L2 资格证明第30分钟已过期且源店仍断 -> local 路线也停止领新任务",
          (st, d.get("code"), d.get("wait_minutes")))
    taskL1extra = create_task(rzhou, "post2-cash", 600, 720, "L1·第35分钟新任务")
    st, bad = call("POST", f"/api/loan-tasks/{taskL1extra['id']}/claim",
                   {"loan_id": lnL1, "mode": "local_profile"}, L1)
    d = detail_of((st, bad))
    check(st == 409 and d["code"] == "QUALIFICATION_RECHECK_UNAVAILABLE",
          "L1 虽有在办任务，第30分钟后领“新任务”同样被停（在办工作不受影响）", (st, d.get("code")))
    st, esc = call("POST", f"/api/loans/{lnL1}/escalate",
                   {"reason": "资格超期+源店延断，保留在办任务并联系主管"}, L1)
    check(st == 200 and esc["journey"]["escalated_min"] == 635 and esc["tasks"][0]["status"] == "running",
          "两路都保当前真实工作去向（L1 任务仍 running）并记录联系主管",
          (st, esc.get("journey"), [t["status"] for t in esc.get("tasks", [])]))
    # t=45 恢复后 L2 可继续
    set_clock(645)
    call("POST", "/api/loans/source-link", {"status": "up", "note": "原店恢复"}, lin)
    st, r = call("POST", f"/api/loan-tasks/{ltL2}/claim",
                 {"loan_id": lnL2, "mode": "local_profile"}, L2)
    check(st == 200 and r["task"]["status"] == "claimed", "恢复+在线重核后 L2 领任务成功", st)
    # 其余 8 位到岗者循环领取（local 路线无交换）
    for i in range(3, 11):
        no = f"L{i:03d}"
        tid = f"lt-scale-L-{i:03d}"
        lid = f"ln-scale-L-{i:03d}"
        st, rr = call("POST", f"/api/loan-tasks/{tid}/claim",
                      {"loan_id": lid, "mode": "local_profile"}, BATCH_T[no])
        check(st == 200, f"local 批次到岗者 {no} 以本地档案领任务（无交换）", (st, detail_of((st, rr)).get("code") if st != 200 else ""))
    st, scL2 = call("GET", "/api/loan-scale/stats", token=lin)
    check(scL2["profiles_created"] == 50 and scL2["exchange_count"] == 0
          and scL2["arrived"] == 10 and scL2["tasks"]["claimed"] + scL2["tasks"]["running"] == 10,
          "local 批次终态：档案 50 份、交换 0 次、10 名到岗者任务全部领取（含1个在办）",
          {k: scL2.get(k) for k in ("profiles_created", "exchange_count", "tasks")})
    print("  📊 [local_profile] 获批50 / 到店10 / 临时档案50份 / 身份交换0次 / t15可办(t30后停) / t35阻断")

    # ---- token_exchange 平行批次（重建，复用同一批自然人）
    set_clock(600)
    st, scT = call("POST", "/api/loan-scale/scenario", {"mode": "token_exchange"}, lin)
    check(st == 200 and scT["approved"] == 50 and scT["arrived"] == 10
          and scT["profiles_created"] == 0 and scT["exchange_count"] == 0,
          "token 剧本：获批50/到店10，不预建任何档案、初始交换0",
          {k: scT.get(k) for k in ("approved", "arrived", "profiles_created", "exchange_count")})
    lnT1, ltT1 = "ln-scale-T-001", "lt-scale-T-001"
    lnT2, ltT2 = "ln-scale-T-002", "lt-scale-T-002"
    # t=10 断连
    set_clock(610)
    call("POST", "/api/loans/source-link",
         {"status": "down", "planned_recover_min": 630, "note": "token路线对照断连"}, lin)
    # t=15：交换被拒，显示实际等待
    set_clock(615)
    st, bad = call("POST", f"/api/loan-tasks/{ltT1}/exchange", {"loan_id": lnT1}, L1)
    d = detail_of((st, bad))
    check(st == 409 and d["code"] == "SOURCE_LINK_DOWN" and d["wait_minutes"] == 15
          and d["planned_recover_min"] == 630,
          "第15分钟 token 路线向原店换权被断连拒绝，回带等待 15 分钟（需等第30分钟恢复）",
          (st, d.get("code"), d.get("wait_minutes")))
    st, bad = call("POST", f"/api/loan-tasks/{ltT1}/claim", {"loan_id": lnT1}, L1)
    check(st == 409 and detail_of((st, bad))["code"] == "LOAN_TOKEN_REQUIRED",
          "未取得令牌时 claim 要求先交换", st)
    # t=30 恢复 -> 交换+领取成功；实际等待 15 分钟
    set_clock(630)
    call("POST", "/api/loans/source-link", {"status": "up", "note": "第30分钟恢复"}, lin)
    st, exT1 = call("POST", f"/api/loan-tasks/{ltT1}/exchange", {"loan_id": lnT1}, L1)
    check(st == 200 and exT1["exchange_seq"] == 1 and exT1["expires_min"] == 660,
          "第30分钟恢复后 T1 换新 30 分钟权（实际等待 630-615=15 分钟）", (st, exT1 if st != 200 else ""))
    st, r = call("POST", f"/api/loan-tasks/{ltT1}/claim",
                 {"loan_id": lnT1, "mode": "token_exchange", "access_token": exT1["token"]}, L1)
    check(st == 200 and r["task"]["status"] == "claimed", "T1 凭新权领取任务成功", st)
    # 延断到 t=35：T2 交换仍被拒
    set_clock(635)
    call("POST", "/api/loans/source-link",
         {"status": "down", "planned_recover_min": 645, "note": "token路线延断"}, lin)
    st, bad = call("POST", f"/api/loan-tasks/{ltT2}/exchange", {"loan_id": lnT2}, L2)
    d = detail_of((st, bad))
    check(st == 409 and d["code"] == "SOURCE_LINK_DOWN",
          "第35分钟延断未恢复：token 路线同样不能取新权", (st, d.get("code")))
    # t=45 恢复后，其余 9 位到岗者每人交换 1 次并领取（T1 已交换）
    set_clock(645)
    call("POST", "/api/loans/source-link", {"status": "up", "note": "恢复"}, lin)
    for i in range(2, 11):
        no = f"L{i:03d}"
        tok = L2 if i == 2 else BATCH_T[no]
        tid = f"lt-scale-T-{i:03d}"
        lid = f"ln-scale-T-{i:03d}"
        st, ex = call("POST", f"/api/loan-tasks/{tid}/exchange", {"loan_id": lid}, tok)
        if st != 200:
            check(False, f"token 批次 {no} 交换成功", (st, ex))
            continue
        st, rr = call("POST", f"/api/loan-tasks/{tid}/claim",
                     {"loan_id": lid, "mode": "token_exchange", "access_token": ex["token"]}, tok)
        check(st == 200, f"token 批次到岗者 {no} 交换1次并领任务", (st, detail_of((st, rr)).get("code") if st != 200 else ""))
    st, scT2 = call("GET", "/api/loan-scale/stats", token=lin)
    check(scT2["profiles_created"] == 0 and scT2["exchange_count"] == 10
          and scT2["arrived"] == 10 and scT2["tasks"]["claimed"] == 10,
          "token 批次终态：档案 0 份、交换恰好 10 次（只给10位到岗者）、10 任务全领取",
          {k: scT2.get(k) for k in ("profiles_created", "exchange_count", "tasks")})
    check(all(p["profile"] is None and p["exchange_count"] == 1 for p in scT2["people"] if p["arrived"]),
          "每位到岗者恰 1 次交换且无本地档案；未到岗40人无交换无档案",
          [(p["person_no"], p["exchange_count"], p["profile"]) for p in scT2["people"][:12]])
    print("  📊 [token_exchange] 获批50 / 到店10 / 临时档案0份 / 身份交换10次 / t15等待15分(t30恢复) / t35仍阻断")
    print("  📊 协议对照结论：档案方案预建50份但断连宽限30分钟；任务方案0冗余档案但每新任务多1次交换、断连即不能取新权。")

    # ============================================================ 审计与列表
    section("G. 审计链与列表聚合")
    st, ev = call("GET", "/api/audit?limit=400", token=lin)
    have = {e["type"] for e in ev["events"]}
    required = {"loan.created", "loan.employee_confirmed", "loan.home_approved", "loan.recv_confirmed",
                "loan.effective", "loan.arrived", "loan.on_site", "loan.work_ended",
                "loan.returned_home", "loan.home_return_confirmed", "loan.cancelled",
                "loan.source_link_changed", "loan.access_exchanged", "loan.task_claimed",
                "loan.source_qualification_revoked", "loan.terminated", "loan.scale_built"}
    missing = required - have
    check(not missing, "借调审计流覆盖创建/三方/生效/四段/取消/断连/交换/领任务/撤资格/终止/规模剧本",
          sorted(missing))
    st, lst = call("GET", "/api/loans", token=lin)
    codes = {l["code"] for l in lst["loans"]}
    check({"LN-001", "LN-002", "LN-003", "LN-004", "LN-005"} <= codes,
          "借调列表含 A–E 五个主案（规模批次 LB-* 另计）", sorted(codes)[:12])
    st, lstf = call("GET", "/api/loans?status=completed", token=zhou)
    check({l["code"] for l in lstf["loans"]} >= {"LN-001", "LN-002"},
          "按状态过滤 completed 含 LN-001（恢复）与 LN-002（reassigned）",
          [l["code"] for l in lstf["loans"]])

    print("\n" + "#" * 82)
    print(f"借调验证完成：PASS={PASS}  FAIL={FAIL}")
    if FAILURES:
        print("失败项：")
        for f in FAILURES:
            print("  -", f)
    print("#" * 82)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
