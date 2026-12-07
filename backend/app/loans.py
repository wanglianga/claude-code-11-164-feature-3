"""跨店借调（feature-3）领域服务。

核心口径（题目规则的确定性实现）：
1. 借调是“原店已发布班内的责任分段”：员工正式所属门店不变，不新建员工、不把借调段当新班重复计工时；
2. 三方齐备才生效：原店主管批准释放的已发布班次范围（可收窄=只同意一半时段）、
   接收店主管确认岗位/时段/负责人、员工本人确认地点与往返说明；
3. 两店固定单程旅途 TRAVEL_MIN_EACH=20 分钟，往返都计入原班释放窗，是不可排其他任务的占用；
   因此接收接班时刻不得早于“原店释放起点 + 去程 20 分钟”，杜绝 8 点原店下班、8 点整到 20 分钟外接班；
4. 整班跨店累计工作量仍按原班计一次（借调不新增 shifts 行），班外前后班休息、接收岗位技能照样终判；
5. 身份接入两条已明确协议都完整实现：
   - local_profile：生效时预建只含自然人号/公开名/岗位时段/受限资格副本的临时档案，
     源店断连时凭 30 分钟内资格证明仍可领任务，超期无法重核即停；结束归并历史、停用档案；
   - token_exchange：每次领新任务先向原店核验换取绑定任务的 30 分钟限时权，断连不能取新权；
6. 资格证明一律只保证 30 分钟新鲜；源资格被撤即时同步，两路都立即停止新任务；
7. 四段行程（到店签到/现场接班/工作结束/返回原店）分别记录；返岗必须原店主管确认，
   员工点“已回”只记录行程，绝不把已被他人承接的原班占回；结束后旧凭证/旧档案重放一律拒绝。

所有时间仍是服务端整数分钟坐标（锚点 2026-12-07 周一 00:00 = 0）。
"""
from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
from typing import Any

from .db import begin_immediate, new_id
from .deps import error
from .serializers import audit_dict, employee_brief, load_maps, shift_dict
from .timeutil import fmt_full
from . import services

# 题目给定的固定值：两店路程 20 分钟（每程）；资格证明/限时权新鲜期 30 分钟。
TRAVEL_MIN_EACH = 20
QUAL_FRESH_MIN = 30
TOKEN_TTL_MIN = 30
BATCH_SIZE = 50
BATCH_ARRIVED = 10
SCALE_T0 = 600          # 规模剧本基准：周一 10:00（资格第 0 分钟核验）
SCALE_RS = 600          # 接收在岗 10:00–12:00（120 分钟）
SCALE_RE = 720
SCALE_HS = SCALE_RS - TRAVEL_MIN_EACH   # 580 释放窗起点（09:40 出发）
SCALE_HE = SCALE_RE + TRAVEL_MIN_EACH   # 740 释放窗终点（12:20 返回）

LOAN_PARTY_LABEL = {
    "home_supervisor": "原店主管",
    "recv_supervisor": "接收店主管",
    "employee": "借调员工本人",
}

LOAN_STATUS_LABEL = {
    "approving": "三方审批中",
    "effective": "已生效·借调进行",
    "completed": "已完成·原店确认返岗",
    "cancelled": "已取消",
    "rejected": "已拒绝",
    "terminated": "已异常终止",
}

ACCESS_MODE_LABEL = {
    "local_profile": "临时本地人员档案",
    "token_exchange": "原店核验·30分钟限时权",
}


# ================================================================ 基础工具

def get_link(conn: sqlite3.Connection) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM source_link_state WHERE id=1").fetchone()
    if row is None:
        conn.execute("INSERT INTO source_link_state(id,status,changed_clock_min) VALUES(1,'up',0)")
        return {"status": "up", "changed_clock_min": 0, "planned_recover_min": None, "note": ""}
    return dict(row)


def set_link(conn: sqlite3.Connection, actor: dict[str, Any], status: str,
             planned_recover_min: int | None, note: str) -> dict[str, Any]:
    now = services.get_now(conn)
    conn.execute(
        "INSERT INTO source_link_state(id,status,changed_clock_min,planned_recover_min,note) "
        "VALUES(1,?,?,?,?) ON CONFLICT(id) DO UPDATE SET status=excluded.status,"
        "changed_clock_min=excluded.changed_clock_min,planned_recover_min=excluded.planned_recover_min,"
        "note=excluded.note",
        (status, now, planned_recover_min, note),
    )
    services.add_event(
        conn, type_="loan.source_link_changed", actor=actor, clock_min=now,
        message=f"原店身份端连接模拟切换为 {'断开' if status == 'down' else '恢复'}（{note or '无备注'}）",
        payload={"status": status, "planned_recover_min": planned_recover_min},
    )
    return get_link(conn)


def loan_fp(rel_s: int, rel_e: int, post_id: str, rs: int, re_: int) -> str:
    raw = f"{int(rel_s)}|{int(rel_e)}|{post_id}|{int(rs)}|{int(re_)}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def current_scope(loan: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    """当前计划范围五元组：原店释放窗 + 接收岗位 + 接收在岗时段。"""
    d = dict(loan)
    t = int(d.get("travel_min_each") or TRAVEL_MIN_EACH)
    rs = d["recv_start_min"] if d["recv_start_min"] is not None else d["want_recv_start_min"]
    re_ = d["recv_end_min"] if d["recv_end_min"] is not None else d["want_recv_end_min"]
    hs = d["home_release_start_min"] if d["home_release_start_min"] is not None else int(d["want_recv_start_min"]) - t
    he = d["home_release_end_min"] if d["home_release_end_min"] is not None else int(d["want_recv_end_min"]) + t
    return {"rel_s": int(hs), "rel_e": int(he), "post_id": d["recv_post_id"],
            "rs": int(rs), "re": int(re_), "travel": t,
            "fp": loan_fp(hs, he, d["recv_post_id"], rs, re_)}


def segment_plan(scope: dict[str, Any]) -> dict[str, int]:
    """由接收在岗段与固定旅途推导四段边界（全部在原班释放窗内）。"""
    t = scope["travel"]
    return {
        "depart_home_min": scope["rs"] - t,    # 离开原店（去程起点）
        "arrive_recv_min": scope["rs"],        # 到达接收店=接班段起点
        "work_end_min": scope["re"],           # 接收岗位段结束
        "depart_recv_min": scope["re"],        # 离开接收店（返程起点）
        "arrive_home_min": scope["re"] + t,    # 返回原店
    }


def skill_covers(conn: sqlite3.Connection, person_id: str, post_id: str,
                 start: int, end: int) -> dict[str, Any] | None:
    """返回覆盖 [start,end) 的技能行；无则返回 None。"""
    rows = conn.execute(
        "SELECT * FROM skills WHERE employee_id=? AND post_id=?", (person_id, post_id)).fetchall()
    for sk in rows:
        if int(sk["valid_from_min"]) <= start and (
                sk["valid_to_min"] is None or int(sk["valid_to_min"]) >= end):
            return dict(sk)
    return None


def person_has_active_qualification_now(conn: sqlite3.Connection, person_id: str,
                                         post_id: str, now: int) -> bool:
    rows = conn.execute(
        "SELECT * FROM skills WHERE employee_id=? AND post_id=?", (person_id, post_id)).fetchall()
    return any(int(sk["valid_from_min"]) <= now and (
        sk["valid_to_min"] is None or int(sk["valid_to_min"]) >= now) for sk in rows)


def _active_loan_overlap(conn: sqlite3.Connection, person_id: str,
                         rel_s: int, rel_e: int, exclude_id: str | None = None) -> dict[str, Any] | None:
    """同一自然人在 [rel_s,rel_e) 占用窗内是否已有审批中/生效借调（两店同刻要人防护）。"""
    rows = conn.execute(
        "SELECT * FROM loan_requests WHERE natural_person_id=? AND status IN ('approving','effective')",
        (person_id,)).fetchall()
    for r in rows:
        if exclude_id and r["id"] == exclude_id:
            continue
        sc = current_scope(r)
        if max(rel_s, sc["rel_s"]) < min(rel_e, sc["rel_e"]):
            return dict(r)
    return None


def evaluate_gates(conn: sqlite3.Connection, loan: sqlite3.Row | dict[str, Any],
                   *, final: bool = True) -> list[dict[str, Any]]:
    """对当前计划做借调专属门禁，返回问题列表（空=通过）。

    工时/休息口径：借调段落在原已发布班内部，不新增班次行，因此整周工时与班外休息
    仍由基线规则引擎对原班表裁决；这里只保证借调窗不越出原班、旅途被释放窗完整覆盖、
    接收岗位资格覆盖在岗段、同人无重叠借调。
    """
    d = dict(loan)
    issues: list[dict[str, Any]] = []
    scope = current_scope(d)
    seg = segment_plan(scope)
    orig = conn.execute("SELECT * FROM shifts WHERE id=?", (d["orig_shift_id"],)).fetchone()
    if not orig:
        return [{"code": "LOAN_ORIG_SHIFT_MISSING", "message": "原班不存在", "facts": {}}]
    # 1) 释放窗（含往返）必须完整落在原已发布班内
    if scope["rel_s"] < int(orig["start_min"]) or scope["rel_e"] > int(orig["end_min"]):
        issues.append({
            "code": "LOAN_WINDOW_OUTSIDE_SHIFT",
            "message": (f"借调占用窗 {scope['rel_s']}–{scope['rel_e']}（含往返各 {scope['travel']} 分钟）"
                        f"超出原班 {orig['code']} 的 {orig['start_min']}–{orig['end_min']}；"
                        "旅途必须计入原班，不能在原班外另占时间"),
            "facts": {"orig_shift_code": orig["code"], "orig_start": orig["start_min"],
                      "orig_end": orig["end_min"], "release_start": scope["rel_s"],
                      "release_end": scope["rel_e"], "travel_each": scope["travel"],
                      "earliest_recv_start": int(orig["start_min"]) + scope["travel"],
                      "latest_recv_end": int(orig["end_min"]) - scope["travel"]},
        })
    # 2) 往返旅途必须被批准释放窗覆盖（接班时刻不能等于原店下班时刻）
    if seg["depart_home_min"] < scope["rel_s"] or seg["arrive_home_min"] > scope["rel_e"]:
        issues.append({
            "code": "LOAN_TRAVEL_NOT_COVERED",
            "message": "往返旅途未完整包含在原店批准释放窗内（禁止原店下班与接收店接班同一时刻）",
            "facts": {**seg, "release_start": scope["rel_s"], "release_end": scope["rel_e"]},
        })
    # 3) 接收岗位资格覆盖整个在岗段
    sk = skill_covers(conn, d["natural_person_id"], scope["post_id"], scope["rs"], scope["re"])
    if sk is None:
        issues.append({
            "code": "LOAN_SKILL_NOT_COVERED",
            "message": f"借调员工不具备接收岗位在 {scope['rs']}–{scope['re']} 整个时段的有效资格",
            "facts": {"person_id": d["natural_person_id"], "post_id": scope["post_id"],
                      "recv_start": scope["rs"], "recv_end": scope["re"]},
        })
    # 4) 同一自然人同刻不能被两店同时占用
    clash = _active_loan_overlap(conn, d["natural_person_id"], scope["rel_s"], scope["rel_e"],
                                 exclude_id=d.get("id"))
    if clash:
        issues.append({
            "code": "LOAN_TIME_CONFLICT",
            "message": f"该员工同一时段已在借调案 {clash['code']}（{LOAN_STATUS_LABEL.get(clash['status'])}）中，两店同刻要人不能同时满足",
            "facts": {"existing_code": clash["code"], "existing_loan_id": clash["id"]},
        })
    return issues


# ================================================================ 序列化装配

def _approval_dicts(conn: sqlite3.Connection, loan_id: str, fp_now: str) -> list[dict[str, Any]]:
    maps = load_maps(conn)
    out = []
    for a in conn.execute("SELECT * FROM loan_approvals WHERE loan_id=? ORDER BY rowid", (loan_id,)):
        ad = dict(a)
        actor = maps["employees"].get(ad["actor_id"]) if ad["actor_id"] else None
        out.append({
            "party": ad["party"],
            "party_label": LOAN_PARTY_LABEL[ad["party"]],
            "decision": ad["decision"],
            "actor_id": ad["actor_id"],
            "actor_name": actor["name"] if actor else None,
            "decided_clock_min": ad["decided_clock_min"],
            "decided_text": fmt_full(ad["decided_clock_min"]) if ad["decided_clock_min"] is not None else None,
            "fingerprint": ad["fingerprint"],
            "fingerprint_matches_now": bool(ad["fingerprint"]) and ad["fingerprint"] == fp_now,
            "note": ad["note"],
            "scope": json.loads(ad["scope_json"] or "{}"),
        })
    return out


def task_dict(conn: sqlite3.Connection, row: sqlite3.Row | dict[str, Any],
              maps: dict[str, Any] | None = None) -> dict[str, Any]:
    d = dict(row)
    maps = maps or load_maps(conn)
    post = maps["posts"].get(d["post_id"])
    store = maps["stores"].get(d["store_id"])
    owner = maps["employees"].get(d.get("owner_id")) if d.get("owner_id") else None
    person = maps["employees"].get(d["natural_person_id"]) if d.get("natural_person_id") else None
    lp = None
    if d.get("local_person_id"):
        lp_row = conn.execute("SELECT * FROM local_persons WHERE id=?", (d["local_person_id"],)).fetchone()
        if lp_row:
            lp = {"id": lp_row["id"], "natural_person_no": lp_row["natural_person_no"],
                  "public_name": lp_row["public_name"], "status": lp_row["status"]}
    loan_code = None
    loan_mode = d.get("access_mode") or ""
    if d.get("loan_id"):
        lr = conn.execute("SELECT code,access_mode,status FROM loan_requests WHERE id=?",
                          (d["loan_id"],)).fetchone()
        if lr:
            loan_code = lr["code"]
            loan_mode = lr["access_mode"]
    return {
        "id": d["id"], "code": d["code"],
        "store_id": d["store_id"], "store_name": store["name"] if store else d["store_id"],
        "post_id": d["post_id"], "post_name": post["name"] if post else d["post_id"],
        "title": d["title"],
        "start_min": d["start_min"], "end_min": d["end_min"],
        "start_text": fmt_full(d["start_min"]), "end_text": fmt_full(d["end_min"]),
        "range_text": f"{fmt_full(d['start_min'])} → {fmt_full(d['end_min'])}",
        "duration_min": int(d["end_min"]) - int(d["start_min"]),
        "owner_id": d.get("owner_id"),
        "owner_name": owner["name"] if owner else None,
        "loan_id": d.get("loan_id"), "loan_code": loan_code,
        "status": d["status"],
        "access_mode": loan_mode,
        "natural_person_id": d.get("natural_person_id"),
        "natural_person_name": person["name"] if person else None,
        "local_person": lp,
        "claimed_clock_min": d.get("claimed_clock_min"),
        "started_clock_min": d.get("started_clock_min"),
        "finished_clock_min": d.get("finished_clock_min"),
        "stopped_clock_min": d.get("stopped_clock_min"),
        "stop_reason": d.get("stop_reason", ""),
        "created_clock_min": d["created_clock_min"],
    }


def loan_detail(conn: sqlite3.Connection, row: sqlite3.Row | None,
                maps: dict[str, Any] | None = None, now: int | None = None) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row)
    maps = maps or load_maps(conn)
    now = services.get_now(conn) if now is None else now
    person = maps["employees"].get(d["natural_person_id"])
    home_store = maps["stores"].get(d["home_store_id"])
    recv_store = maps["stores"].get(d["recv_store_id"])
    recv_post = maps["posts"].get(d["recv_post_id"])
    recv_owner = maps["employees"].get(d["recv_owner_id"]) if d.get("recv_owner_id") else None
    orig = conn.execute("SELECT * FROM shifts WHERE id=?", (d["orig_shift_id"],)).fetchone()
    scope = current_scope(d)
    seg = segment_plan(scope)

    approvals = _approval_dicts(conn, d["id"], scope["fp"])
    tasks = [task_dict(conn, r, maps) for r in conn.execute(
        "SELECT * FROM loan_tasks WHERE loan_id=? ORDER BY start_min,rowid", (d["id"],))]
    profiles = [dict(r) for r in conn.execute(
        "SELECT id,natural_person_id,natural_person_no,public_name,status,created_clock_min,"
        "merged_clock_min FROM local_persons WHERE loan_id=?", (d["id"],))]
    tokens = [dict(r) for r in conn.execute(
        "SELECT token,loan_id,task_id,issued_clock_min,expires_clock_min,status,exchange_seq "
        "FROM loan_access_tokens WHERE loan_id=? ORDER BY issued_clock_min,rowid", (d["id"],))]
    ledger = [dict(r) for r in conn.execute(
        "SELECT id,natural_person_id,loan_id,task_id,store_id,post_id,start_min,end_min,minutes,"
        "access_mode,local_person_id,clock_min FROM person_loan_work WHERE loan_id=? ORDER BY clock_min,rowid",
        (d["id"],))]
    timeline = [audit_dict(r) for r in conn.execute(
        "SELECT * FROM audit_events WHERE request_id=? ORDER BY clock_min,rowid", (d["id"],))]
    link = get_link(conn)
    qual_fresh = d["qual_expires_min"] is not None and now <= int(d["qual_expires_min"])
    issues = evaluate_gates(conn, d) if d["status"] in ("approving", "effective") else []

    # 分段时间轴（计划 + 实际记录）
    timeline_segments = [
        {"key": "home_before", "label": "原店在岗（借调前责任段）",
         "start_min": orig["start_min"] if orig else None, "end_min": seg["depart_home_min"],
         "kind": "home", "responsibility": person["name"] if person else d["natural_person_id"]},
        {"key": "travel_out", "label": f"去程旅途 {scope['travel']} 分钟（不可排任务占用）",
         "start_min": seg["depart_home_min"], "end_min": seg["arrive_recv_min"],
         "kind": "travel"},
        {"key": "arrive_recv", "label": "到店签到", "at_min": d["arrived_recv_min"],
         "plan_min": seg["arrive_recv_min"], "kind": "milestone"},
        {"key": "on_site", "label": f"接收店在岗·{recv_post['name'] if recv_post else d['recv_post_id']}",
         "start_min": scope["rs"], "end_min": scope["re"], "kind": "on_site"},
        {"key": "on_site_milestone", "label": "现场接班记录", "at_min": d["on_site_min"],
         "plan_min": scope["rs"], "kind": "milestone"},
        {"key": "work_end", "label": "工作结束记录", "at_min": d["work_end_min"],
         "plan_min": scope["re"], "kind": "milestone"},
        {"key": "travel_back", "label": f"返程旅途 {scope['travel']} 分钟（不可排任务占用）",
         "start_min": seg["depart_recv_min"], "end_min": seg["arrive_home_min"],
         "kind": "travel"},
        {"key": "return_home", "label": "返回原店记录", "at_min": d["returned_home_min"],
         "plan_min": seg["arrive_home_min"], "kind": "milestone"},
        {"key": "home_after", "label": "返回原店后责任段（需原店确认恢复）",
         "start_min": seg["arrive_home_min"], "end_min": orig["end_min"] if orig else None,
         "kind": "home"},
    ]

    # 自然人工时归并口径：原班分钟（借调段已在其中，不叠加）+ 借调任务分段分钟（仅展示）
    home_minutes = 0
    if orig:
        # 该自然人当前所有已发布/工作表班次按周 0 口径仅用于本剧本周；这里给原班时长作事实
        home_minutes = int(orig["end_min"]) - int(orig["start_min"])
    loan_segment_minutes = sum(int(x["minutes"]) for x in ledger)

    return {
        "id": d["id"], "code": d["code"], "batch_code": d["batch_code"],
        "status": d["status"], "status_label": LOAN_STATUS_LABEL.get(d["status"], d["status"]),
        "access_mode": d["access_mode"], "access_mode_label": ACCESS_MODE_LABEL[d["access_mode"]],
        "person": employee_brief(person),
        "home_store": dict(home_store) if home_store else None,
        "recv_store": dict(recv_store) if recv_store else None,
        "orig_shift": shift_dict(orig, maps) if orig else None,
        "recv_post": dict(recv_post) if recv_post else None,
        "recv_owner": employee_brief(recv_owner),
        "want_recv_start_min": d["want_recv_start_min"],
        "want_recv_end_min": d["want_recv_end_min"],
        "home_release_start_min": d["home_release_start_min"],
        "home_release_end_min": d["home_release_end_min"],
        "recv_start_min": d["recv_start_min"], "recv_end_min": d["recv_end_min"],
        "travel_min_each": d["travel_min_each"], "travel_note": d["travel_note"],
        "scope": scope, "segments": seg, "segment_timeline": timeline_segments,
        "approvals": approvals,
        "tasks": tasks,
        "profiles": profiles,
        "tokens": [{"token": t["token"][:8] + "…", "task_id": t["task_id"],
                    "issued_clock_min": t["issued_clock_min"],
                    "expires_clock_min": t["expires_clock_min"],
                    "expires_text": fmt_full(t["expires_clock_min"]), "status": t["status"],
                    "exchange_seq": t["exchange_seq"]} for t in tokens],
        "exchange_count": len(tokens),
        "ledger": ledger,
        "timeline": timeline,
        "link": link,
        "qualification": {
            "verified_min": d["qual_verified_min"],
            "verified_text": fmt_full(d["qual_verified_min"]) if d["qual_verified_min"] is not None else None,
            "expires_min": d["qual_expires_min"],
            "expires_text": fmt_full(d["qual_expires_min"]) if d["qual_expires_min"] is not None else None,
            "fresh": qual_fresh,
            "remaining_min": max(0, int(d["qual_expires_min"]) - now) if d["qual_expires_min"] is not None else None,
            "source_revoked": bool(d["source_revoked"]),
            "fresh_ttl_min": QUAL_FRESH_MIN,
        },
        "journey": {
            "arrived_recv_min": d["arrived_recv_min"],
            "arrived_text": fmt_full(d["arrived_recv_min"]) if d["arrived_recv_min"] is not None else None,
            "on_site_min": d["on_site_min"],
            "on_site_text": fmt_full(d["on_site_min"]) if d["on_site_min"] is not None else None,
            "work_end_min": d["work_end_min"],
            "work_end_text": fmt_full(d["work_end_min"]) if d["work_end_min"] is not None else None,
            "returned_home_min": d["returned_home_min"],
            "returned_text": fmt_full(d["returned_home_min"]) if d["returned_home_min"] is not None else None,
            "escalated_min": d["escalated_min"],
            "escalate_reason": d["escalate_reason"],
        },
        "resume_status": d["resume_status"],
        "resume_shift_id": d["resume_shift_id"],
        "cancel_reason": d["cancel_reason"],
        "cancelled_by": d["cancelled_by"],
        "cancelled_min": d["cancelled_min"],
        "terminate_reason": d["terminate_reason"],
        "terminated_by": d["terminated_by"],
        "terminated_min": d["terminated_min"],
        "created_clock_min": d["created_clock_min"],
        "created_text": fmt_full(d["created_clock_min"]),
        "effective_clock_min": d["effective_clock_min"],
        "effective_text": fmt_full(d["effective_clock_min"]) if d["effective_clock_min"] is not None else None,
        "finished_clock_min": d["finished_clock_min"],
        "now_min": now,
        "plan_issues": issues,
        "activation_blocked": issues if d["status"] == "approving" and _all_approvals_ready(conn, d["id"]) else [],
        "natural_summary": {
            "person_id": d["natural_person_id"],
            "employee_no": person["employee_no"] if person else None,
            "name": person["name"] if person else None,
            "home_shift_minutes_in_orig": home_minutes,
            "loan_segment_minutes": loan_segment_minutes,
            "note": "借调在岗与往返均是原已发布班内分段，工时按原班只计一次；临时档案不是新员工，任务历史归并到同一自然人。",
        },
    }


def _all_approvals_ready(conn: sqlite3.Connection, loan_id: str) -> bool:
    rows = conn.execute("SELECT party,decision,fingerprint FROM loan_approvals WHERE loan_id=?",
                        (loan_id,)).fetchall()
    if len(rows) != 3:
        return False
    return all(r["decision"] in ("approved", "confirmed") for r in rows)


def list_loans(conn: sqlite3.Connection, *, status: str | None = None,
               mode: str | None = None) -> list[dict[str, Any]]:
    sql = "SELECT * FROM loan_requests WHERE 1=1"
    args: list[Any] = []
    if status:
        sql += " AND status=?"; args.append(status)
    if mode:
        sql += " AND access_mode=?"; args.append(mode)
    sql += " ORDER BY created_clock_min DESC, rowid DESC"
    maps = load_maps(conn)
    return [loan_detail(conn, r, maps) for r in conn.execute(sql, args).fetchall()]


def _load_loan(conn: sqlite3.Connection, loan_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM loan_requests WHERE id=?", (loan_id,)).fetchone()
    if not row:
        raise error(404, "LOAN_NOT_FOUND", "借调案不存在")
    return row


def _approval(conn: sqlite3.Connection, loan_id: str, party: str) -> sqlite3.Row:
    return conn.execute("SELECT * FROM loan_approvals WHERE loan_id=? AND party=?",
                        (loan_id, party)).fetchone()


def _reset_employee_confirmation(conn: sqlite3.Connection, loan_id: str, now: int) -> None:
    """共享范围（释放窗/接收时段/岗位）变化后，员工针对旧范围的地点往返确认必须重做。"""
    conn.execute(
        "UPDATE loan_approvals SET decision='pending', actor_id=NULL, decided_clock_min=NULL, "
        "fingerprint='', note='' WHERE loan_id=? AND party='employee' AND decision='confirmed'",
        (loan_id,))


# ================================================================ 创建与三方审批

def create_loan(conn: sqlite3.Connection, actor: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    begin_immediate(conn)
    try:
        now = services.get_now(conn)
        role = actor["role"]
        if role == "employee":
            person_id = actor["id"]
            if body.get("employee_id") and body["employee_id"] != actor["id"]:
                raise error(403, "FORBIDDEN", "员工只能以本人名义发起跨店借调")
        else:
            person_id = body.get("employee_id") or actor["id"]
        person = conn.execute("SELECT * FROM employees WHERE id=?", (person_id,)).fetchone()
        if not person:
            raise error(404, "EMPLOYEE_NOT_FOUND", "借调员工不存在")

        orig_id = body.get("orig_shift_id")
        orig = conn.execute("SELECT * FROM shifts WHERE id=?", (orig_id,)).fetchone()
        if not orig:
            raise error(404, "SHIFT_NOT_FOUND", "原店已发布班次不存在")
        resp = conn.execute("SELECT * FROM responsibilities WHERE shift_id=?", (orig_id,)).fetchone()
        if not resp:
            raise error(409, "ORIG_NOT_PUBLISHED", "借调只能挂在已正式发布、有责任快照的原班内")
        if resp["assignee_id"] != person_id:
            raise error(403, "NOT_ORIG_OWNER",
                        f"原班 {orig['code']} 当前责任人不是 {person['name']}，不能以其名义发起借调")
        home_store_id = person["home_store_id"] or orig["store_id"]
        if orig["store_id"] != home_store_id:
            raise error(422, "HOME_STORE_MISMATCH", "原班门店与员工正式所属门店不一致")

        recv_store_id = body.get("recv_store_id")
        recv_store = conn.execute("SELECT * FROM stores WHERE id=?", (recv_store_id,)).fetchone()
        if not recv_store:
            raise error(404, "RECV_STORE_NOT_FOUND", "接收门店不存在")
        if recv_store_id == home_store_id:
            raise error(422, "SAME_STORE", "跨店借调的接收店必须是另一家门店")

        post_id = body.get("recv_post_id")
        post = conn.execute("SELECT * FROM posts WHERE id=?", (post_id,)).fetchone()
        if not post or post["store_id"] != recv_store_id:
            raise error(404, "RECV_POST_NOT_FOUND", "接收岗位不存在或不属于接收门店")

        rs = int(body["recv_start_min"]); re_ = int(body["recv_end_min"])
        if re_ <= rs:
            raise error(422, "BAD_INTERVAL", "接收岗位时段结束必须晚于开始")
        mode = body.get("access_mode", "local_profile")
        if mode not in ("local_profile", "token_exchange"):
            raise error(422, "BAD_ACCESS_MODE", "access_mode 必须是 local_profile 或 token_exchange")

        t = TRAVEL_MIN_EACH
        hs0, he0 = rs - t, re_ + t
        if hs0 < int(orig["start_min"]) or he0 > int(orig["end_min"]):
            raise error(422, "TRAVEL_WINDOW_OUTSIDE_SHIFT",
                        f"往返各 {t} 分钟的旅途必须计入原班 {orig['code']} 内："
                        f"申请接收 {fmt_full(rs)}–{fmt_full(re_)} 时，占用窗为 {hs0}–{he0}，"
                        f"超出原班 {orig['start_min']}–{orig['end_min']}；"
                        f"若原班 {fmt_full(orig['end_min'])} 才下班，则最早 {fmt_full(orig['end_min'] + t)} 才能到接收店接班",
                        facts={"orig_start": orig["start_min"], "orig_end": orig["end_min"],
                               "release_start": hs0, "release_end": he0, "travel_each": t,
                               "earliest_recv_start": int(orig["start_min"]) + t,
                               "latest_recv_end": int(orig["end_min"]) - t})
        clash = _active_loan_overlap(conn, person_id, hs0, he0)
        if clash:
            raise error(409, "LOAN_TIME_CONFLICT",
                        f"该员工在申请时段已有借调案 {clash['code']}，两店同刻要人不能同时满足",
                        existing_code=clash["code"], existing_loan_id=clash["id"])
        if skill_covers(conn, person_id, post_id, rs, re_) is None:
            raise error(422, "LOAN_SKILL_NOT_COVERED",
                        f"{person['name']} 对接收岗位 {post['name']} 在申请时段没有有效资格，不能发起借调")

        # code 形如 LN-001（批量剧本使用 LB- 前缀，不占用 LN 序列）
        seq_row = conn.execute(
            "SELECT COALESCE(MAX(CAST(SUBSTR(code,4) AS INTEGER)),0) AS m FROM loan_requests WHERE code LIKE 'LN-%'").fetchone()
        code = f"LN-{int(seq_row['m']) + 1:03d}"
        loan_id = new_id("ln-")
        op = new_id("op-")
        travel_note = body.get("travel_note") or (
            f"原店（{conn.execute('SELECT name FROM stores WHERE id=?',(home_store_id,)).fetchone()['name']}）"
            f"与接收店（{recv_store['name']}）相距固定 {t} 分钟；去程 {t} 分钟、返程 {t} 分钟，均在原班内占时")
        conn.execute(
            "INSERT INTO loan_requests(id,code,batch_code,natural_person_id,home_store_id,recv_store_id,"
            "orig_shift_id,recv_post_id,access_mode,want_recv_start_min,want_recv_end_min,"
            "travel_min_each,travel_note,status,created_clock_min,operation_id) "
            "VALUES(?,?, '',?,?,?,?,?,?,?,?,?,?,'approving',?,?)",
            (loan_id, code, person_id, home_store_id, recv_store_id, orig_id, post_id, mode,
             rs, re_, t, travel_note, now, op),
        )
        scope0 = loan_fp(hs0, he0, post_id, rs, re_)
        # 三方审批行（员工行视提交时是否已确认而定）
        conn.execute(
            "INSERT INTO loan_approvals(id,loan_id,party,decision,created_clock_min) VALUES(?,?, 'home_supervisor','pending',?)",
            (new_id("la-"), loan_id, now))
        conn.execute(
            "INSERT INTO loan_approvals(id,loan_id,party,decision,created_clock_min) VALUES(?,?, 'recv_supervisor','pending',?)",
            (new_id("la-"), loan_id, now))
        emp_confirmed = bool(body.get("employee_confirmed"))
        emp_scope = json.dumps({"kind": "employee_location_roundtrip",
                                "location": recv_store["name"], "address": recv_store["address"],
                                "travel_each": t, "travel_note": travel_note},
                               ensure_ascii=False, separators=(",", ":"))
        if emp_confirmed:
            conn.execute(
                "INSERT INTO loan_approvals(id,loan_id,party,decision,actor_id,decided_clock_min,"
                "fingerprint,scope_json,note,created_clock_min) VALUES(?,?, 'employee','confirmed',?,?,?,?,?,?,?)",
                (new_id("la-"), loan_id, person_id, now, scope0, emp_scope,
                 body.get("employee_note", "我确认接收店地点与往返安排"), now))
        else:
            conn.execute(
                "INSERT INTO loan_approvals(id,loan_id,party,decision,created_clock_min) VALUES(?,?, 'employee','pending',?)",
                (new_id("la-"), loan_id, now))
        services.add_event(
            conn, type_="loan.created", operation_id=op, request_id=loan_id, actor=actor, clock_min=now,
            message=f"{actor['name']} 发起跨店借调 {code}：{person['name']} 就 {orig['code']} 分段借调至 {recv_store['name']}·{post['name']}（{mode}）",
            payload={"code": code, "person": person_id, "orig_shift": orig["code"],
                     "recv_store": recv_store_id, "post": post_id, "recv_start": rs, "recv_end": re_,
                     "release_window": [hs0, he0], "mode": mode, "employee_confirmed": emp_confirmed},
        )
        conn.commit()
        return loan_detail(conn, _load_loan(conn, loan_id))
    except Exception:
        conn.rollback()
        raise


def employee_confirm_loan(conn: sqlite3.Connection, actor: dict[str, Any], loan_id: str,
                          note: str = "") -> dict[str, Any]:
    begin_immediate(conn)
    try:
        now = services.get_now(conn)
        loan = _load_loan(conn, loan_id)
        if loan["status"] != "approving":
            raise error(409, "LOAN_NOT_APPROVING",
                        f"借调案 {loan['code']} 当前为 {LOAN_STATUS_LABEL.get(loan['status'])}，不能再确认",
                        current=loan_detail(conn, loan))
        if actor["id"] != loan["natural_person_id"]:
            raise error(403, "NOT_THE_BORROWED_EMPLOYEE", "只有借调员工本人能确认地点与往返说明")
        scope = current_scope(loan)
        recv_store = conn.execute("SELECT * FROM stores WHERE id=?", (loan["recv_store_id"],)).fetchone()
        a = _approval(conn, loan_id, "employee")
        conn.execute(
            "UPDATE loan_approvals SET decision='confirmed', actor_id=?, decided_clock_min=?, "
            "fingerprint=?, scope_json=?, note=? WHERE id=?",
            (actor["id"], now, scope["fp"],
             json.dumps({"kind": "employee_location_roundtrip",
                         "location": recv_store["name"], "address": recv_store["address"],
                         "travel_each": scope["travel"],
                         "depart_home_min": segment_plan(scope)["depart_home_min"],
                         "arrive_home_min": segment_plan(scope)["arrive_home_min"],
                         "travel_note": loan["travel_note"]}, ensure_ascii=False, separators=(",", ":")),
             note or "我确认接收门店地点、岗位时段与往返安排", a["id"]))
        services.add_event(conn, type_="loan.employee_confirmed", request_id=loan_id, actor=actor,
                           clock_min=now,
                           message=f"{actor['name']} 确认 {loan['code']} 的接收地点与往返说明（固定旅途 {scope['travel']} 分钟/程）",
                           payload={"fingerprint": scope["fp"], "scope": scope})
        conn.commit()
        return maybe_activate(conn, loan_id, actor)
    except Exception:
        conn.rollback()
        raise


def home_approve_loan(conn: sqlite3.Connection, actor: dict[str, Any], loan_id: str,
                      body: dict[str, Any]) -> dict[str, Any]:
    begin_immediate(conn)
    try:
        now = services.get_now(conn)
        loan = _load_loan(conn, loan_id)
        if loan["status"] != "approving":
            raise error(409, "LOAN_NOT_APPROVING", f"借调案 {loan['code']} 已结束（{loan['status']}）",
                        current=loan_detail(conn, loan))
        if actor["role"] != "supervisor" or actor.get("home_store_id") != loan["home_store_id"]:
            raise error(403, "FORBIDDEN_ROLE", "只有原店主管（与借调员工正式所属门店一致）能批准释放班次范围")
        a = _approval(conn, loan_id, "home_supervisor")
        if a["decision"] == "approved":
            raise error(409, "HOME_ALREADY_DECIDED", "原店主管已批准过释放范围；如需调整请由员工重新发起或先拒绝",
                        current=loan_detail(conn, loan))
        orig = conn.execute("SELECT * FROM shifts WHERE id=?", (loan["orig_shift_id"],)).fetchone()
        scope_now = current_scope(loan)
        # 批准窗口：不传=同意员工申请的完整释放窗；传了只能在当前申请占用 envelope 内收窄
        if body.get("release_start_min") is not None and body.get("release_end_min") is not None:
            hs = int(body["release_start_min"]); he = int(body["release_end_min"])
            if he <= hs:
                raise error(422, "BAD_RELEASE_WINDOW", "批准释放窗口结束必须晚于开始")
            if hs < int(orig["start_min"]) or he > int(orig["end_min"]):
                raise error(422, "RELEASE_OUTSIDE_SHIFT", "批准释放范围必须是原已发布班次内的区间")
            env_s, env_e = scope_now["rel_s"], scope_now["rel_e"]
            if hs < env_s or he > env_e:
                raise error(422, "RELEASE_EXCEEDS_REQUEST",
                            "原店主管只能在员工申请释放的范围内批准（可收窄，不能扩大）",
                            requested=[env_s, env_e], approved=[hs, he])
            narrowed = (hs != env_s or he != env_e)
        else:
            hs, he = scope_now["rel_s"], scope_now["rel_e"]
            narrowed = False
        conn.execute("UPDATE loan_requests SET home_release_start_min=?, home_release_end_min=? WHERE id=?",
                     (hs, he, loan_id))
        # 范围变化使员工已作的旧确认失效（接收店尚未确认时其时段仍是申请值，指纹随释放窗变化）
        _reset_employee_confirmation(conn, loan_id, now)
        fp = loan_fp(hs, he, loan["recv_post_id"], scope_now["rs"], scope_now["re"])
        feasible = {"recv_earliest": hs + TRAVEL_MIN_EACH, "recv_latest": he - TRAVEL_MIN_EACH,
                    "max_on_site_minutes": max(0, he - hs - 2 * TRAVEL_MIN_EACH)}
        conn.execute(
            "UPDATE loan_approvals SET decision='approved', actor_id=?, decided_clock_min=?, "
            "fingerprint=?, scope_json=?, note=? WHERE id=?",
            (actor["id"], now, fp,
             json.dumps({"release_start": hs, "release_end": he, "narrowed": narrowed,
                         "feasible_recv_window": feasible}, ensure_ascii=False, separators=(",", ":")),
             body.get("note", "原店主管批准释放该已发布班次范围" + ("（已收窄为一半时段）" if narrowed else "")),
             a["id"]))
        services.add_event(conn, type_="loan.home_approved", request_id=loan_id, actor=actor, clock_min=now,
                           message=(f"原店主管 {actor['name']} 批准 {loan['code']} 释放范围 {hs}–{he}"
                                    + ("（只同意部分时段，接收在岗须在扣除往返后的可行窗内）" if narrowed else "（完整同意申请释放窗）")),
                           payload={"release_start": hs, "release_end": he, "narrowed": narrowed,
                                    "feasible_recv_window": feasible})
        conn.commit()
        return maybe_activate(conn, loan_id, actor)
    except Exception:
        conn.rollback()
        raise


def recv_confirm_loan(conn: sqlite3.Connection, actor: dict[str, Any], loan_id: str,
                      body: dict[str, Any]) -> dict[str, Any]:
    begin_immediate(conn)
    try:
        now = services.get_now(conn)
        loan = _load_loan(conn, loan_id)
        if loan["status"] != "approving":
            raise error(409, "LOAN_NOT_APPROVING", f"借调案 {loan['code']} 已结束（{loan['status']}）",
                        current=loan_detail(conn, loan))
        if actor["role"] not in ("supervisor", "lead") or actor.get("home_store_id") != loan["recv_store_id"]:
            raise error(403, "FORBIDDEN_ROLE", "只有接收店主管/现场负责人能确认岗位、时段与负责人")
        a = _approval(conn, loan_id, "recv_supervisor")
        post_id = body.get("post_id") or loan["recv_post_id"]
        post = conn.execute("SELECT * FROM posts WHERE id=?", (post_id,)).fetchone()
        if not post or post["store_id"] != loan["recv_store_id"]:
            raise error(404, "RECV_POST_NOT_FOUND", "确认岗位不属于接收店；借调批准不得扩成所有店权限")
        rs = int(body["recv_start_min"]); re_ = int(body["recv_end_min"])
        if re_ <= rs:
            raise error(422, "BAD_INTERVAL", "接收时段结束必须晚于开始")
        owner_id = body.get("owner_id") or actor["id"]
        owner = conn.execute("SELECT * FROM employees WHERE id=?", (owner_id,)).fetchone()
        if not owner or owner["home_store_id"] != loan["recv_store_id"] or owner["role"] not in ("supervisor", "lead"):
            raise error(422, "RECV_OWNER_INVALID", "接收店负责人必须是接收店的主管或现场负责人")
        # 与原店批准释放窗的交叉约束：往返必须在释放窗内
        if loan["home_release_start_min"] is not None:
            hs, he = loan["home_release_start_min"], loan["home_release_end_min"]
            if rs - TRAVEL_MIN_EACH < hs or re_ + TRAVEL_MIN_EACH > he:
                raise error(422, "RECV_WINDOW_NOT_FIT_RELEASE",
                            f"接收在岗 {rs}–{re_} 加上往返各 {TRAVEL_MIN_EACH} 分钟后，"
                            f"超出原店批准释放窗 {hs}–{he}；请收窄接收时段或请原店重新批准范围",
                            facts={"release": [hs, he], "feasible_recv": [hs + TRAVEL_MIN_EACH,
                                                                         he - TRAVEL_MIN_EACH]})
        else:
            orig = conn.execute("SELECT * FROM shifts WHERE id=?", (loan["orig_shift_id"],)).fetchone()
            if rs - TRAVEL_MIN_EACH < int(orig["start_min"]) or re_ + TRAVEL_MIN_EACH > int(orig["end_min"]):
                raise error(422, "RECV_WINDOW_OUTSIDE_SHIFT", "接收时段+往返超出原班范围")
        if skill_covers(conn, loan["natural_person_id"], post_id, rs, re_) is None:
            raise error(422, "LOAN_SKILL_NOT_COVERED", "借调员工对确认岗位/时段没有有效资格")
        clash = _active_loan_overlap(conn, loan["natural_person_id"], rs - TRAVEL_MIN_EACH,
                                     re_ + TRAVEL_MIN_EACH, exclude_id=loan_id)
        if clash:
            raise error(409, "LOAN_TIME_CONFLICT", f"与借调案 {clash['code']} 时间冲突（两店同刻要人）",
                        existing_code=clash["code"])
        conn.execute(
            "UPDATE loan_requests SET recv_post_id=?, recv_start_min=?, recv_end_min=?, recv_owner_id=? WHERE id=?",
            (post_id, rs, re_, owner_id, loan_id))
        _reset_employee_confirmation(conn, loan_id, now)
        fp = loan_fp(loan["home_release_start_min"] if loan["home_release_start_min"] is not None
                     else rs - TRAVEL_MIN_EACH,
                     loan["home_release_end_min"] if loan["home_release_end_min"] is not None
                     else re_ + TRAVEL_MIN_EACH, post_id, rs, re_)
        conn.execute(
            "UPDATE loan_approvals SET decision='confirmed', actor_id=?, decided_clock_min=?, "
            "fingerprint=?, scope_json=?, note=? WHERE id=?",
            (actor["id"], now, fp,
             json.dumps({"post_id": post_id, "post_name": post["name"], "recv_start": rs, "recv_end": re_,
                         "owner_id": owner_id, "owner_name": owner["name"]}, ensure_ascii=False,
                         separators=(",", ":")),
             body.get("note", f"接收店确认 {post['name']} 时段与负责人 {owner['name']}"), a["id"]))
        services.add_event(conn, type_="loan.recv_confirmed", request_id=loan_id, actor=actor, clock_min=now,
                           message=f"接收店主管 {actor['name']} 确认 {loan['code']}：{post['name']} {rs}–{re_}，负责人 {owner['name']}",
                           payload={"post": post_id, "recv_start": rs, "recv_end": re_, "owner": owner_id})
        conn.commit()
        return maybe_activate(conn, loan_id, actor)
    except Exception:
        conn.rollback()
        raise


def reject_loan(conn: sqlite3.Connection, actor: dict[str, Any], loan_id: str,
                 party: str, reason: str = "") -> dict[str, Any]:
    begin_immediate(conn)
    try:
        now = services.get_now(conn)
        loan = _load_loan(conn, loan_id)
        if loan["status"] != "approving":
            raise error(409, "LOAN_NOT_APPROVING", f"借调案 {loan['code']} 已结束", current=loan_detail(conn, loan))
        if party == "home":
            if actor["role"] != "supervisor" or actor.get("home_store_id") != loan["home_store_id"]:
                raise error(403, "FORBIDDEN_ROLE", "只有原店主管可拒绝")
            pkey, etype, label = "home_supervisor", "loan.home_rejected", "原店主管拒绝释放班次范围"
        else:
            if actor["role"] not in ("supervisor", "lead") or actor.get("home_store_id") != loan["recv_store_id"]:
                raise error(403, "FORBIDDEN_ROLE", "只有接收店主管/负责人可拒绝")
            pkey, etype, label = "recv_supervisor", "loan.recv_rejected", "接收店主管拒绝确认"
        a = _approval(conn, loan_id, pkey)
        conn.execute("UPDATE loan_approvals SET decision='rejected', actor_id=?, decided_clock_min=?, note=? WHERE id=?",
                     (actor["id"], now, reason or label, a["id"]))
        conn.execute("UPDATE loan_requests SET status='rejected' WHERE id=?", (loan_id,))
        services.add_event(conn, type_=etype, request_id=loan_id, actor=actor, clock_min=now,
                           message=f"{label}：{reason or '未填写原因'}；未生效，原班责任仍由原店安排",
                           payload={"reason": reason})
        conn.commit()
        return loan_detail(conn, _load_loan(conn, loan_id))
    except Exception:
        conn.rollback()
        raise


# ================================================================ 三方齐备 -> 生效

def maybe_activate(conn: sqlite3.Connection, loan_id: str, actor: dict[str, Any] | None = None) -> dict[str, Any]:
    """三方齐备且门禁通过则在独立立即事务内生效并按协议 provision 接入能力。"""
    loan = _load_loan(conn, loan_id)
    if loan["status"] != "approving":
        return loan_detail(conn, loan)
    apprs = {a["party"]: a for a in conn.execute(
        "SELECT * FROM loan_approvals WHERE loan_id=?", (loan_id,)).fetchall()}
    if len(apprs) < 3:
        return loan_detail(conn, loan)
    home_a, recv_a, emp_a = apprs["home_supervisor"], apprs["recv_supervisor"], apprs["employee"]
    if home_a["decision"] != "approved" or recv_a["decision"] != "confirmed" or emp_a["decision"] != "confirmed":
        return loan_detail(conn, loan)
    scope = current_scope(loan)
    if emp_a["fingerprint"] != scope["fp"]:
        # 员工确认针对的不是最终范围（理论上重置逻辑已处理，这里双保险）
        return loan_detail(conn, loan)
    issues = evaluate_gates(conn, loan)
    if issues:
        return loan_detail(conn, loan)  # 审批行已落盘；详情带 activation_blocked，前端/脚本可见

    begin_immediate(conn)
    try:
        now = services.get_now(conn)
        op = new_id("op-")
        conn.execute(
            "UPDATE loan_requests SET status='effective', effective_clock_min=?, qual_verified_min=?, "
            "qual_expires_min=? WHERE id=?",
            (now, now, now + QUAL_FRESH_MIN, loan_id))
        profile_id = None
        if loan["access_mode"] == "local_profile":
            # 预建临时本地人员档案：只含自然人号、公开名、本次岗位时段 + 受限资格副本（不含密码/角色）
            sk = skill_covers(conn, loan["natural_person_id"], loan["recv_post_id"],
                              scope["rs"], scope["re"])
            person = conn.execute("SELECT employee_no,name FROM employees WHERE id=?",
                                 (loan["natural_person_id"],)).fetchone()
            profile_id = new_id("lp-")
            conn.execute(
                "INSERT INTO local_persons(id,loan_id,natural_person_id,natural_person_no,public_name,"
                "store_id,post_id,start_min,end_min,copied_qual_json,status,created_clock_min) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,'active',?)",
                (profile_id, loan_id, loan["natural_person_id"], person["employee_no"], person["name"],
                 loan["recv_store_id"], loan["recv_post_id"], scope["rs"], scope["re"],
                 json.dumps({"post_id": loan["recv_post_id"],
                             "skill_id": sk["id"] if sk else None,
                             "valid_from_min": sk["valid_from_min"] if sk else None,
                             "valid_to_min": sk["valid_to_min"] if sk else None,
                             "copied_at_min": now, "restricted": True}, ensure_ascii=False,
                            separators=(",", ":")), now))
        services.add_event(
            conn, type_="loan.effective", operation_id=op, request_id=loan_id, actor=actor, clock_min=now,
            message=(f"借调 {loan['code']} 三方齐备并通过时间/旅途/工时口径/资格/冲突门禁，正式生效；"
                     f"接入协议={ACCESS_MODE_LABEL[loan['access_mode']]}"
                     + (f"，已预建受限临时档案 {profile_id}" if profile_id else "，不预建档案，按任务交换30分钟权")),
            payload={"scope": scope, "segments": segment_plan(scope), "profile_id": profile_id,
                     "qual_expires_min": now + QUAL_FRESH_MIN},
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return loan_detail(conn, _load_loan(conn, loan_id))


# ================================================================ 行程四段与异常

def _require_person_or_recv_staff(conn: sqlite3.Connection, actor: dict[str, Any], loan: sqlite3.Row) -> None:
    if actor["id"] == loan["natural_person_id"]:
        return
    if actor["role"] in ("supervisor", "lead") and actor.get("home_store_id") == loan["recv_store_id"]:
        return
    raise error(403, "FORBIDDEN", "只有借调员工本人或接收店负责人能记录该行程")


def arrive_loan(conn: sqlite3.Connection, actor: dict[str, Any], loan_id: str, note: str = "") -> dict[str, Any]:
    begin_immediate(conn)
    try:
        now = services.get_now(conn)
        loan = _load_loan(conn, loan_id)
        if loan["status"] != "effective":
            raise error(409, "LOAN_NOT_EFFECTIVE", f"借调案 {loan['code']} 未生效或已结束，不能记录到店签到",
                        current=loan_detail(conn, loan))
        _require_person_or_recv_staff(conn, actor, loan)
        if loan["arrived_recv_min"] is not None:
            conn.commit()
            return loan_detail(conn, loan)  # 幂等
        conn.execute("UPDATE loan_requests SET arrived_recv_min=? WHERE id=?", (now, loan_id))
        scope = current_scope(loan)
        delta = now - scope["rs"]
        services.add_event(conn, type_="loan.arrived", request_id=loan_id, actor=actor, clock_min=now,
                           message=f"到店签到：{actor['name']} 记录 {loan['code']} 员工到达接收店"
                                   + (f"（较计划接班 {delta:+d} 分钟）" if delta else "（准时）"),
                           payload={"at_min": now, "plan_recv_start": scope["rs"], "delta_min": delta,
                                    "note": note})
        conn.commit()
        return loan_detail(conn, _load_loan(conn, loan_id))
    except Exception:
        conn.rollback()
        raise


def escalate_loan(conn: sqlite3.Connection, actor: dict[str, Any], loan_id: str, reason: str) -> dict[str, Any]:
    begin_immediate(conn)
    try:
        now = services.get_now(conn)
        loan = _load_loan(conn, loan_id)
        if loan["status"] not in ("effective", "approving"):
            raise error(409, "LOAN_NOT_ACTIVE", "借调案已结束，无需升级联系主管")
        conn.execute("UPDATE loan_requests SET escalated_min=?, escalate_reason=? WHERE id=?",
                     (now, reason or "资格核查受阻/连接异常，联系双方主管", loan_id))
        services.add_event(conn, type_="loan.escalated", request_id=loan_id, actor=actor, clock_min=now,
                           message=f"已联系主管：{reason or '当前资格无法重新核查，保留真实工作去向并上报'}",
                           payload={"reason": reason, "link": get_link(conn)["status"]})
        conn.commit()
        return loan_detail(conn, _load_loan(conn, loan_id))
    except Exception:
        conn.rollback()
        raise


def cancel_loan(conn: sqlite3.Connection, actor: dict[str, Any], loan_id: str, reason: str = "") -> dict[str, Any]:
    begin_immediate(conn)
    try:
        now = services.get_now(conn)
        loan = _load_loan(conn, loan_id)
        if loan["status"] not in ("approving", "effective"):
            raise error(409, "LOAN_NOT_CANCELLABLE", f"借调案 {loan['code']} 状态 {loan['status']}，不能取消",
                        current=loan_detail(conn, loan))
        is_person = actor["id"] == loan["natural_person_id"]
        is_home_sup = actor["role"] == "supervisor" and actor.get("home_store_id") == loan["home_store_id"]
        is_recv_staff = actor["role"] in ("supervisor", "lead") and actor.get("home_store_id") == loan["recv_store_id"]
        is_scheduler = actor["role"] == "scheduler"
        if not (is_person or is_home_sup or is_recv_staff or is_scheduler):
            raise error(403, "FORBIDDEN", "只有借调员工、双方主管或排班员可以取消借调")
        stage = "审批中" if loan["status"] == "approving" else (
            "途中（已出发未到店）" if loan["arrived_recv_min"] is None else "在岗期间")
        _revoke_access(conn, loan_id, now, "cancelled")
        conn.execute(
            "UPDATE loan_requests SET status='cancelled', cancel_reason=?, cancelled_by=?, cancelled_min=? WHERE id=?",
            (reason or f"{stage}取消", actor["id"], now, loan_id))
        services.add_event(conn, type_="loan.cancelled", request_id=loan_id, actor=actor, clock_min=now,
                           message=f"借调 {loan['code']} 在{stage}被取消：{reason or '未填写原因'}；"
                                   "接收店后续能力与未开始任务已收回，原班责任仍归原店",
                           payload={"stage": stage, "reason": reason})
        conn.commit()
        return loan_detail(conn, _load_loan(conn, loan_id))
    except Exception:
        conn.rollback()
        raise


def terminate_loan(conn: sqlite3.Connection, actor: dict[str, Any], loan_id: str, reason: str) -> dict[str, Any]:
    begin_immediate(conn)
    try:
        now = services.get_now(conn)
        loan = _load_loan(conn, loan_id)
        if loan["status"] != "effective":
            raise error(409, "LOAN_NOT_EFFECTIVE", "只有已生效借调可以异常终止", current=loan_detail(conn, loan))
        if not (actor["role"] in ("supervisor", "lead") or actor["role"] == "scheduler"):
            raise error(403, "FORBIDDEN_ROLE", "只有主管/负责人/排班员可以终止借调")
        _revoke_access(conn, loan_id, now, "terminated")
        conn.execute(
            "UPDATE loan_requests SET status='terminated', terminate_reason=?, terminated_by=?, terminated_min=? WHERE id=?",
            (reason or "资格失效/超期无法核查，停止新任务并联系主管", actor["id"], now, loan_id))
        services.add_event(conn, type_="loan.terminated", request_id=loan_id, actor=actor, clock_min=now,
                           message=f"借调 {loan['code']} 被异常终止：{reason}；剩余任务停止、接收权限收回",
                           payload={"reason": reason})
        conn.commit()
        return loan_detail(conn, _load_loan(conn, loan_id))
    except Exception:
        conn.rollback()
        raise


def revoke_source_qualification(conn: sqlite3.Connection, actor: dict[str, Any], loan_id: str,
                                 reason: str = "") -> dict[str, Any]:
    """模拟“源资格被撤”：置撤销标记、把对应技能有效期收至当前时刻、立即吊销全部限时权。

    两条接入路线在每次领任务时都会实时检查该状态/技能，因此撤销即时同步，不存在
    “来源已撤却仍显示资格有效”的窗口。
    """
    begin_immediate(conn)
    try:
        now = services.get_now(conn)
        loan = _load_loan(conn, loan_id)
        if loan["status"] not in ("effective", "approving"):
            raise error(409, "LOAN_NOT_ACTIVE", "借调案已结束")
        sk = skill_covers(conn, loan["natural_person_id"], loan["recv_post_id"],
                          loan["recv_start_min"] or loan["want_recv_start_min"],
                          loan["recv_end_min"] or loan["want_recv_end_min"])
        if sk:
            conn.execute("UPDATE skills SET valid_to_min=? WHERE id=?", (now, sk["id"]))
        conn.execute("UPDATE loan_requests SET source_revoked=1 WHERE id=?", (loan_id,))
        conn.execute("UPDATE loan_access_tokens SET status='revoked' WHERE loan_id=? AND status='active'",
                     (loan_id,))
        services.add_event(conn, type_="loan.source_qualification_revoked", request_id=loan_id,
                           actor=actor, clock_min=now,
                           message=f"原店来源资格被撤（{reason or '源端撤销'}）：接收店两路协议立即停止新任务，已发限时权全部吊销",
                           payload={"reason": reason, "skill_id": sk["id"] if sk else None,
                                    "skill_valid_to": now})
        conn.commit()
        return loan_detail(conn, _load_loan(conn, loan_id))
    except Exception:
        conn.rollback()
        raise


def return_home(conn: sqlite3.Connection, actor: dict[str, Any], loan_id: str, note: str = "") -> dict[str, Any]:
    """员工记录“返回原店”。这只是行程事实，绝不改变原班责任、不自动恢复原岗。"""
    begin_immediate(conn)
    try:
        now = services.get_now(conn)
        loan = _load_loan(conn, loan_id)
        if loan["status"] != "effective":
            raise error(409, "LOAN_NOT_EFFECTIVE", "借调未生效或已结束，不能记录返回原店",
                        current=loan_detail(conn, loan))
        if actor["id"] != loan["natural_person_id"]:
            raise error(403, "NOT_THE_BORROWED_EMPLOYEE", "只有借调员工本人能记录返回原店")
        open_tasks = conn.execute(
            "SELECT code,status FROM loan_tasks WHERE loan_id=? AND status IN ('open','claimed','running')",
            (loan_id,)).fetchall()
        if open_tasks:
            raise error(409, "TASKS_STILL_OPEN",
                        "仍有接收店任务未完成或未被负责人停止，不能记录返岗",
                        open_tasks=[dict(t) for t in open_tasks])
        if loan["returned_home_min"] is None:
            conn.execute("UPDATE loan_requests SET returned_home_min=? WHERE id=?", (now, loan_id))
        services.add_event(conn, type_="loan.returned_home", request_id=loan_id, actor=actor, clock_min=now,
                           message=f"员工记录返回原店（{note or '往返完成'}）；原岗位是否恢复需原店主管确认，点击“已回”不会自动占回班次",
                           payload={"at_min": now, "note": note})
        conn.commit()
        return loan_detail(conn, _load_loan(conn, loan_id))
    except Exception:
        conn.rollback()
        raise


def home_return_confirm(conn: sqlite3.Connection, actor: dict[str, Any], loan_id: str,
                        body: dict[str, Any]) -> dict[str, Any]:
    """原店主管确认返岗与原岗处置：原班责任仍在本人 -> 归位恢复；已被他人承接 -> 不得占回。"""
    begin_immediate(conn)
    try:
        now = services.get_now(conn)
        loan = _load_loan(conn, loan_id)
        if loan["status"] != "effective":
            raise error(409, "LOAN_NOT_EFFECTIVE", "借调案不在生效状态，无法做返岗确认",
                        current=loan_detail(conn, loan))
        if actor["role"] != "supervisor" or actor.get("home_store_id") != loan["home_store_id"]:
            raise error(403, "FORBIDDEN_ROLE", "只有原店主管能确认员工返岗与原岗位恢复")
        if loan["returned_home_min"] is None:
            raise error(409, "NOT_RETURNED_YET", "员工尚未记录返回原店，不能确认返岗")
        orig = conn.execute("SELECT * FROM shifts WHERE id=?", (loan["orig_shift_id"],)).fetchone()
        resp = conn.execute("SELECT * FROM responsibilities WHERE shift_id=?", (loan["orig_shift_id"],)).fetchone()
        current_owner = resp["assignee_id"] if resp else orig["assignee_id"]
        choice = body.get("resume", "auto")
        resume_status = "resumed"
        resume_shift_id = None
        if current_owner != loan["natural_person_id"]:
            # 原班在借调期间已通过换班/代班被别人承接：员工“已回”也不能占回
            if choice == "new_shift":
                sid = body.get("resume_shift_id")
                rs2 = conn.execute("SELECT * FROM responsibilities WHERE shift_id=?", (sid,)).fetchone()
                if not rs2 or rs2["assignee_id"] != loan["natural_person_id"]:
                    raise error(422, "RESUME_SHIFT_INVALID", "另行安排的原店班必须是该员工当前承担的已发布班")
                resume_status, resume_shift_id = "new_shift", sid
            else:
                resume_status = "reassigned"
        elif choice == "reassigned":
            resume_status = "reassigned"
        # 收尾：收回接收店后续能力、停止剩余任务、归并临时档案历史
        _finalize_access(conn, loan_id, now)
        conn.execute(
            "UPDATE loan_requests SET status='completed', resume_status=?, resume_shift_id=?, "
            "finished_clock_min=? WHERE id=?",
            (resume_status, resume_shift_id, now, loan_id))
        op = new_id("op-")
        if resume_status == "resumed":
            conn.execute(
                "INSERT INTO assignment_history(id,shift_id,employee_id,old_employee_id,change_type,"
                "ref_type,ref_id,operation_id,clock_min,note) VALUES(?,?,?,?,'loan_segment_resume',"
                "'loan_request',?,?,?,?)",
                (new_id("his-"), loan["orig_shift_id"], loan["natural_person_id"],
                 loan["natural_person_id"], loan_id, op, now,
                 f"跨店借调 {loan['code']} 结束：班内借调分段（含往返旅途）归位，原班责任仍归本人，工时不重复计"))
        services.add_event(
            conn, type_="loan.home_return_confirmed", operation_id=op, request_id=loan_id,
            actor=actor, clock_min=now,
            message=(f"原店主管确认 {loan['code']} 返岗：{resume_status}"
                     + ("，原班剩余责任归位本人" if resume_status == "resumed"
                        else f"；原班当前责任人已是 {current_owner}，不自动占回（需另办安排）"
                        if resume_status == "reassigned" else f"；改按新班 {resume_shift_id} 安排")),
            payload={"resume_status": resume_status, "resume_shift_id": resume_shift_id,
                     "orig_shift_current_owner": current_owner})
        conn.commit()
        return loan_detail(conn, _load_loan(conn, loan_id))
    except Exception:
        conn.rollback()
        raise


def _revoke_access(conn: sqlite3.Connection, loan_id: str, now: int, target: str) -> None:
    """取消/终止时：吊销 token、停用档案、停止该案绑定的未结任务。"""
    conn.execute("UPDATE loan_access_tokens SET status='revoked' WHERE loan_id=? AND status='active'", (loan_id,))
    lp_status = "cancelled" if target == "cancelled" else "deactivated"
    conn.execute("UPDATE local_persons SET status=?, merged_clock_min=? WHERE loan_id=? AND status='active'",
                (lp_status, now, loan_id))
    conn.execute(
        "UPDATE loan_tasks SET status='stopped', stopped_clock_min=?, stop_reason='借调案结束/取消，收回后续能力' "
        "WHERE loan_id=? AND status IN ('open','claimed','running')", (now, loan_id))


def _finalize_access(conn: sqlite3.Connection, loan_id: str, now: int) -> None:
    """正常完成：token 吊销；临时档案标记 merged（历史已在 person_loan_work 归并到自然人）；剩余任务停止。"""
    conn.execute("UPDATE loan_access_tokens SET status='revoked' WHERE loan_id=? AND status='active'", (loan_id,))
    conn.execute("UPDATE local_persons SET status='merged', merged_clock_min=? WHERE loan_id=? AND status='active'",
                (now, loan_id))
    conn.execute(
        "UPDATE loan_tasks SET status='stopped', stopped_clock_min=?, stop_reason='借调结束，停止剩余任务' "
        "WHERE loan_id=? AND status IN ('open','claimed','running')", (now, loan_id))


# ================================================================ 接收店本地任务系统

def create_task(conn: sqlite3.Connection, actor: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    now = services.get_now(conn)
    store_id = body.get("store_id") or "store-2"
    store = conn.execute("SELECT * FROM stores WHERE id=?", (store_id,)).fetchone()
    if not store:
        raise error(404, "STORE_NOT_FOUND", "门店不存在")
    post = conn.execute("SELECT * FROM posts WHERE id=?", (body["post_id"],)).fetchone()
    if not post or post["store_id"] != store_id:
        raise error(404, "POST_NOT_FOUND", "岗位不属于该接收门店")
    s, e = int(body["start_min"]), int(body["end_min"])
    if e <= s:
        raise error(422, "BAD_INTERVAL", "任务时段非法")
    # 权限：排班员，或该接收店主管/负责人
    if actor["role"] != "scheduler" and not (
            actor["role"] in ("supervisor", "lead") and actor.get("home_store_id") == store_id):
        raise error(403, "FORBIDDEN_ROLE", "只有接收店主管/负责人或排班员能登记本地任务")
    seq = conn.execute("SELECT COALESCE(MAX(CAST(SUBSTR(code,4) AS INTEGER)),0) m FROM loan_tasks WHERE code LIKE 'LT-%'").fetchone()
    code = body.get("code") or f"LT-{int(seq['m']) + 1:03d}"
    if conn.execute("SELECT 1 FROM loan_tasks WHERE code=?", (code,)).fetchone():
        code = f"LT-{new_id()[:6].upper()}"
    owner_id = body.get("owner_id") or (actor["id"] if actor["role"] in ("supervisor", "lead") else "emp-rlead")
    loan_id = body.get("loan_id")
    if loan_id:
        loan = _load_loan(conn, loan_id)
        if loan["recv_store_id"] != store_id or loan["recv_post_id"] != post["id"]:
            raise error(422, "TASK_LOAN_SCOPE_MISMATCH", "任务门店/岗位必须与借调批准范围一致")
        if s < int(loan["recv_start_min"] or loan["want_recv_start_min"]) or \
                e > int(loan["recv_end_min"] or loan["want_recv_end_min"]):
            raise error(422, "TASK_LOAN_TIME_MISMATCH", "任务时段必须落在借调批准的接收在岗段内")
    tid = new_id("lt-")
    conn.execute(
        "INSERT INTO loan_tasks(id,code,store_id,post_id,title,start_min,end_min,owner_id,loan_id,status,created_clock_min) "
        "VALUES(?,?,?,?,?,?,?,?,?,'open',?)",
        (tid, code, store_id, post["id"], body.get("title") or f"{post['name']}任务", s, e, owner_id, loan_id, now))
    services.add_event(conn, type_="loan.task_created", actor=actor, clock_min=now,
                       message=f"接收店登记本地任务 {code}：{body.get('title') or post['name']} {s}–{e}"
                               + (f"（绑定借调案 {loan['code']}）" if loan_id else ""),
                       payload={"task_id": tid, "code": code, "loan_id": loan_id})
    conn.commit()
    maps = load_maps(conn)
    return task_dict(conn, conn.execute("SELECT * FROM loan_tasks WHERE id=?", (tid,)).fetchone(), maps)


def list_tasks(conn: sqlite3.Connection, store_id: str | None = None) -> dict[str, Any]:
    sql = "SELECT * FROM loan_tasks WHERE 1=1"
    args: list[Any] = []
    if store_id:
        sql += " AND store_id=?"; args.append(store_id)
    sql += " ORDER BY start_min,rowid"
    maps = load_maps(conn)
    tasks = [task_dict(conn, r, maps) for r in conn.execute(sql, args).fetchall()]
    return {"tasks": tasks, "link": get_link(conn), "now_min": services.get_now(conn)}


def _authorize_new_task(conn: sqlite3.Connection, loan: sqlite3.Row, task: sqlite3.Row,
                        now: int, body: dict[str, Any]) -> dict[str, Any]:
    """领新任务（claim）前的统一接入门禁；返回接入上下文。"""
    if loan["status"] != "effective":
        raise error(409, "LOAN_NOT_ACTIVE",
                    f"借调案 {loan['code']} 状态 {LOAN_STATUS_LABEL.get(loan['status'])}，不能领取新任务"
                    "（结束后的旧授权/旧档案重放一律拒绝）",
                    current=loan_detail(conn, loan))
    # 范围不放宽：任务必须属于接收店、岗位与批准岗位一致、时段落在批准在岗段内
    if task["store_id"] != loan["recv_store_id"] or task["post_id"] != loan["recv_post_id"]:
        raise error(403, "SCOPE_POST_MISMATCH", "接收店只能安排借调批准的岗位，不能把借调批准扩成所有店权限")
    scope = current_scope(loan)
    if task["start_min"] < scope["rs"] or task["end_min"] > scope["re"]:
        raise error(403, "SCOPE_TIME_MISMATCH",
                    f"任务时段必须落在借调批准的接收在岗段 {scope['rs']}–{scope['re']} 内")
    # 源资格被撤：即时同步，两路都停
    if loan["source_revoked"]:
        raise error(409, "SOURCE_QUALIFICATION_REVOKED",
                    "原店来源资格已被撤销并即时同步，不能领取新任务；请联系主管处理")
    if skill_covers(conn, loan["natural_person_id"], loan["recv_post_id"],
                    task["start_min"], task["end_min"]) is None:
        raise error(409, "SOURCE_QUALIFICATION_REVOKED", "源岗位资格当前不再覆盖任务时段，停止新任务")
    link = get_link(conn)
    mode = body.get("mode") or loan["access_mode"]
    if mode != loan["access_mode"]:
        raise error(400, "ACCESS_MODE_MISMATCH", "接入路线必须与借调案登记的协议一致，角色权限不因路线放宽")

    # 资格证明 30 分钟新鲜度：过期则尝试向原店重新核查
    proof_fresh = loan["qual_expires_min"] is not None and now <= int(loan["qual_expires_min"])
    if not proof_fresh:
        if link["status"] == "up" and person_has_active_qualification_now(
                conn, loan["natural_person_id"], loan["recv_post_id"], now):
            conn.execute("UPDATE loan_requests SET qual_verified_min=?, qual_expires_min=? WHERE id=?",
                          (now, now + QUAL_FRESH_MIN, loan["id"]))
            proof_fresh = True
        else:
            wait_hint = None
            if link["status"] == "down" and link.get("planned_recover_min"):
                wait_hint = max(0, int(link["planned_recover_min"]) - now)
            raise error(409, "QUALIFICATION_RECHECK_UNAVAILABLE",
                        f"借调资格证明已超过 {QUAL_FRESH_MIN} 分钟新鲜期，且原店身份端"
                        + ("断开、无法重新核查" if link["status"] == "down" else "资格核查未通过")
                        + "；两路协议都必须停止领取新任务，并保留当前真实工作去向、联系主管",
                        link=link, wait_minutes=wait_hint,
                        qual_expires_min=loan["qual_expires_min"])

    if mode == "local_profile":
        lp = conn.execute("SELECT * FROM local_persons WHERE loan_id=?", (loan["id"],)).fetchone()
        if not lp or lp["status"] != "active":
            raise error(409, "LOCAL_PROFILE_UNAVAILABLE",
                        "临时本地档案不存在或已结束/归并，不能继续以本地人员身份领任务")
        if body.get("local_person_id") and body["local_person_id"] != lp["id"]:
            raise error(403, "LOCAL_PROFILE_MISMATCH", "本地档案与借调案不匹配")
        return {"mode": mode, "local_person": lp, "token": None,
                "degraded": link["status"] == "down", "proof_fresh": True}

    # token_exchange：必须携带本任务有效的 30 分钟限时权
    token = body.get("access_token")
    if not token:
        raise error(409, "LOAN_TOKEN_REQUIRED",
                    "该借调采用“按任务向原店核验换取30分钟限时权”协议，请先调用交换接口取得令牌",
                    exchange_path=f"/api/loan-tasks/{task['id']}/exchange")
    tr = conn.execute("SELECT * FROM loan_access_tokens WHERE token=?", (token,)).fetchone()
    if not tr or tr["loan_id"] != loan["id"] or tr["task_id"] != task["id"]:
        raise error(409, "LOAN_TOKEN_INVALID", "限时权与本借调案/任务不匹配（旧授权不能跨案重放）")
    if tr["status"] == "revoked":
        raise error(409, "LOAN_TOKEN_REVOKED", "该限时权已被吊销（借调结束或源资格撤销），旧授权重放被拒绝")
    if tr["status"] == "expired" or now > int(tr["expires_clock_min"]):
        conn.execute("UPDATE loan_access_tokens SET status='expired' WHERE token=?", (token,))
        raise error(409, "LOAN_TOKEN_EXPIRED", f"限时权已超过 {TOKEN_TTL_MIN} 分钟，请重新向原店核验交换")
    return {"mode": mode, "local_person": None, "token": tr,
            "degraded": False, "proof_fresh": proof_fresh}


def exchange_token(conn: sqlite3.Connection, actor: dict[str, Any], task_id: str,
                   body: dict[str, Any]) -> dict[str, Any]:
    """token_exchange 路线：按任务向原店核验身份/资格，换取绑定该任务的 30 分钟限时权。"""
    begin_immediate(conn)
    try:
        now = services.get_now(conn)
        task = conn.execute("SELECT * FROM loan_tasks WHERE id=?", (task_id,)).fetchone()
        if not task:
            raise error(404, "TASK_NOT_FOUND", "接收店任务不存在")
        loan_id = body.get("loan_id") or task["loan_id"]
        loan = _load_loan(conn, loan_id)
        if actor["id"] != loan["natural_person_id"]:
            raise error(403, "NOT_THE_BORROWED_EMPLOYEE", "只有借调员工本人能向原店核验换取限时权")
        if loan["status"] != "effective":
            raise error(409, "LOAN_NOT_ACTIVE", "借调案未生效或已结束，不能交换新权",
                        current=loan_detail(conn, loan))
        if loan["source_revoked"] or skill_covers(
                conn, loan["natural_person_id"], loan["recv_post_id"],
                task["start_min"], task["end_min"]) is None:
            raise error(409, "SOURCE_QUALIFICATION_REVOKED", "源资格已被撤或不再覆盖任务，拒绝换权")
        link = get_link(conn)
        if link["status"] == "down":
            wait = max(0, int(link["planned_recover_min"]) - now) if link.get("planned_recover_min") else None
            raise error(409, "SOURCE_LINK_DOWN",
                        "原店身份端断开，无法完成身份核验；按任务协议不能取得新限时权，"
                        "需等待原店恢复后重新交换（已有的在办工作不受影响）",
                        link=link, wait_minutes=wait,
                        planned_recover_min=link.get("planned_recover_min"))
        # 核验通过：刷新资格证明并签发新令牌
        conn.execute("UPDATE loan_requests SET qual_verified_min=?, qual_expires_min=? WHERE id=?",
                     (now, now + QUAL_FRESH_MIN, loan["id"]))
        seq_row = conn.execute(
            "SELECT COUNT(*) c FROM loan_access_tokens WHERE loan_id=?", (loan["id"],)).fetchone()
        seq = int(seq_row["c"]) + 1
        token = secrets.token_urlsafe(24)
        conn.execute(
            "INSERT INTO loan_access_tokens(token,loan_id,task_id,natural_person_id,post_id,"
            "start_min,end_min,issued_clock_min,expires_clock_min,status,exchange_seq) "
            "VALUES(?,?,?,?,?,?,?,?,?,'active',?)",
            (token, loan["id"], task_id, loan["natural_person_id"], loan["recv_post_id"],
             task["start_min"], task["end_min"], now, now + TOKEN_TTL_MIN, seq))
        services.add_event(conn, type_="loan.access_exchanged", request_id=loan["id"], actor=actor,
                           clock_min=now,
                           message=f"第 {seq} 次向原店核验成功，为任务 {task['code']} 换取 {TOKEN_TTL_MIN} 分钟限时权",
                           payload={"task_id": task_id, "exchange_seq": seq,
                                    "expires_min": now + TOKEN_TTL_MIN, "mode": "token_exchange"})
        conn.commit()
        return {"token": token, "token_preview": token[:8] + "…", "task_id": task_id,
                "loan_id": loan["id"], "exchange_seq": seq, "exchange_count": seq,
                "issued_min": now, "expires_min": now + TOKEN_TTL_MIN,
                "expires_text": fmt_full(now + TOKEN_TTL_MIN), "ttl_min": TOKEN_TTL_MIN,
                "link": get_link(conn)}
    except Exception:
        conn.rollback()
        raise


def claim_task(conn: sqlite3.Connection, actor: dict[str, Any], task_id: str,
                body: dict[str, Any], token_header: str | None = None) -> dict[str, Any]:
    begin_immediate(conn)
    try:
        now = services.get_now(conn)
        task = conn.execute("SELECT * FROM loan_tasks WHERE id=?", (task_id,)).fetchone()
        if not task:
            raise error(404, "TASK_NOT_FOUND", "任务不存在")
        loan_id = body.get("loan_id") or task["loan_id"]
        loan = _load_loan(conn, loan_id)
        if actor["id"] != loan["natural_person_id"] and not (
                actor["role"] in ("supervisor", "lead") and actor.get("home_store_id") == loan["recv_store_id"]):
            raise error(403, "FORBIDDEN", "只能由借调员工本人（或接收店负责人代操作）领取该任务")
        if task["status"] != "open":
            raise error(409, "TASK_NOT_OPEN", f"任务 {task['code']} 当前状态为 {task['status']}，不能领取",
                        task=task_dict(conn, task))
        if token_header and not body.get("access_token"):
            body = {**body, "access_token": token_header}
        ctx = _authorize_new_task(conn, loan, task, now, body)
        conn.execute(
            "UPDATE loan_tasks SET status='claimed', access_mode=?, natural_person_id=?, "
            "local_person_id=?, access_token=?, claimed_clock_min=?, loan_id=COALESCE(loan_id,?) WHERE id=?",
            (ctx["mode"], loan["natural_person_id"],
             ctx["local_person"]["id"] if ctx["local_person"] else None,
             ctx["token"]["token"] if ctx["token"] else None, now, loan["id"], task_id))
        services.add_event(conn, type_="loan.task_claimed", request_id=loan["id"], actor=actor, clock_min=now,
                           message=f"领取接收店任务 {task['code']}（{ACCESS_MODE_LABEL[ctx['mode']]}"
                                   + ("，源店断连但在30分钟资格期内凭本地档案办理" if ctx.get("degraded") else "") + "）",
                           payload={"task_id": task_id, "mode": ctx["mode"], "degraded": ctx.get("degraded"),
                                    "local_person_id": ctx["local_person"]["id"] if ctx["local_person"] else None})
        conn.commit()
        return _task_action_payload(conn, task_id, loan["id"], ctx)
    except Exception:
        conn.rollback()
        raise


def start_task(conn: sqlite3.Connection, actor: dict[str, Any], task_id: str,
               body: dict[str, Any]) -> dict[str, Any]:
    """现场接班：已领取任务 -> 进行中，并记录借调案“现场接班”里程碑。"""
    begin_immediate(conn)
    try:
        now = services.get_now(conn)
        task = conn.execute("SELECT * FROM loan_tasks WHERE id=?", (task_id,)).fetchone()
        if not task:
            raise error(404, "TASK_NOT_FOUND", "任务不存在")
        loan = _load_loan(conn, body.get("loan_id") or task["loan_id"])
        _assert_task_actor(actor, loan, task)
        if task["status"] != "claimed":
            raise error(409, "TASK_NOT_CLAIMED", f"任务当前为 {task['status']}，需先领取再现场接班")
        conn.execute("UPDATE loan_tasks SET status='running', started_clock_min=? WHERE id=?", (now, task_id))
        if loan["on_site_min"] is None:
            conn.execute("UPDATE loan_requests SET on_site_min=? WHERE id=?", (now, loan["id"]))
        services.add_event(conn, type_="loan.on_site", request_id=loan["id"], actor=actor, clock_min=now,
                           message=f"现场接班：{task['code']}（{task['title']}）开始，员工已在接收店岗位",
                           payload={"task_id": task_id, "at_min": now})
        conn.commit()
        return _task_action_payload(conn, task_id, loan["id"])
    except Exception:
        conn.rollback()
        raise


def complete_task(conn: sqlite3.Connection, actor: dict[str, Any], task_id: str,
                  body: dict[str, Any]) -> dict[str, Any]:
    """工作结束：进行中 -> 完成，写自然人借调工时台账；全部任务结束时回写借调案工作结束里程碑。"""
    begin_immediate(conn)
    try:
        now = services.get_now(conn)
        task = conn.execute("SELECT * FROM loan_tasks WHERE id=?", (task_id,)).fetchone()
        if not task:
            raise error(404, "TASK_NOT_FOUND", "任务不存在")
        loan = _load_loan(conn, body.get("loan_id") or task["loan_id"])
        _assert_task_actor(actor, loan, task)
        if task["status"] != "running":
            raise error(409, "TASK_NOT_RUNNING", f"任务当前为 {task['status']}，不能结束")
        started = task["started_clock_min"] or now
        minutes = max(1, now - int(started))
        conn.execute("UPDATE loan_tasks SET status='done', finished_clock_min=? WHERE id=?", (now, task_id))
        conn.execute(
            "INSERT INTO person_loan_work(id,natural_person_id,loan_id,task_id,store_id,post_id,"
            "start_min,end_min,minutes,access_mode,local_person_id,clock_min) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (new_id("plw-"), loan["natural_person_id"], loan["id"], task_id, task["store_id"],
             task["post_id"], started, now, minutes, task["access_mode"] or loan["access_mode"],
             task["local_person_id"], now))
        remaining = conn.execute(
            "SELECT COUNT(*) c FROM loan_tasks WHERE loan_id=? AND status IN ('claimed','running')",
            (loan["id"],)).fetchone()["c"]
        if remaining == 0 and loan["work_end_min"] is None:
            conn.execute("UPDATE loan_requests SET work_end_min=? WHERE id=?", (now, loan["id"]))
        services.add_event(conn, type_="loan.work_ended", request_id=loan["id"], actor=actor, clock_min=now,
                           message=f"工作结束：任务 {task['code']} 完成，实际在岗 {minutes} 分钟（台账归并到同一自然人，不重复计原班工时）",
                           payload={"task_id": task_id, "minutes": minutes, "remaining_open": int(remaining)})
        conn.commit()
        return _task_action_payload(conn, task_id, loan["id"])
    except Exception:
        conn.rollback()
        raise


def stop_task(conn: sqlite3.Connection, actor: dict[str, Any], task_id: str,
              reason: str = "") -> dict[str, Any]:
    """接收店负责人停止剩余任务（借调结束/异常时收回后续能力）。"""
    begin_immediate(conn)
    try:
        now = services.get_now(conn)
        task = conn.execute("SELECT * FROM loan_tasks WHERE id=?", (task_id,)).fetchone()
        if not task:
            raise error(404, "TASK_NOT_FOUND", "任务不存在")
        if actor["role"] not in ("supervisor", "lead") or actor.get("home_store_id") != task["store_id"]:
            raise error(403, "FORBIDDEN_ROLE", "只有接收店主管/现场负责人能停止任务")
        if task["status"] in ("done", "stopped"):
            raise error(409, "TASK_FINISHED", f"任务已 {task['status']}，无需停止")
        conn.execute("UPDATE loan_tasks SET status='stopped', stopped_clock_min=?, stop_reason=? WHERE id=?",
                     (now, reason or "接收店停止该任务", task_id))
        if task["loan_id"]:
            services.add_event(conn, type_="loan.task_stopped", request_id=task["loan_id"], actor=actor,
                               clock_min=now, message=f"接收店停止任务 {task['code']}：{reason or '主管决定'}",
                               payload={"task_id": task_id, "reason": reason})
        conn.commit()
        maps = load_maps(conn)
        return task_dict(conn, conn.execute("SELECT * FROM loan_tasks WHERE id=?", (task_id,)).fetchone(), maps)
    except Exception:
        conn.rollback()
        raise


def _assert_task_actor(actor: dict[str, Any], loan: sqlite3.Row, task: sqlite3.Row) -> None:
    if actor["id"] == loan["natural_person_id"]:
        return
    if actor["role"] in ("supervisor", "lead") and actor.get("home_store_id") == task["store_id"]:
        return
    raise error(403, "FORBIDDEN", "只有借调员工本人或接收店负责人能操作该任务")


def _task_action_payload(conn: sqlite3.Connection, task_id: str, loan_id: str,
                         ctx: dict[str, Any] | None = None) -> dict[str, Any]:
    maps = load_maps(conn)
    task = task_dict(conn, conn.execute("SELECT * FROM loan_tasks WHERE id=?", (task_id,)).fetchone(), maps)
    loan = loan_detail(conn, _load_loan(conn, loan_id), maps)
    return {"task": task, "loan": loan, "access": {
        "mode": (ctx or {}).get("mode", task["access_mode"]),
        "degraded": (ctx or {}).get("degraded", False),
        "link": get_link(conn)}}


# ================================================================ 50 人 / 10 到岗规模剧本

def build_scale_scenario(conn: sqlite3.Connection, mode: str) -> dict[str, Any]:
    """构造确定性规模剧本：50 名已三方获批生效的借调；前 10 人已到店并各有一个接收任务。

    - local_profile：为 50 人预建 50 份受限临时档案（profiles_created=50），不产生交换；
    - token_exchange：不建档案（profiles_created=0），到岗者每次领任务前交换（由验证脚本/页面驱动计数）。
    时间轴锚定 SCALE_T0=周一10:00（资格第 0 分钟核验，证明有效期到 +30）。
    重复调用会清掉上一个规模批次后重建（同一批 50 名自然人与原班复用）。
    """
    if mode not in ("local_profile", "token_exchange"):
        raise error(422, "BAD_MODE", "mode 必须是 local_profile 或 token_exchange")
    begin_immediate(conn)
    try:
        batch_code = f"LB-SCALE-{mode[0].upper()}"
        # 重建前清掉所有历史规模批次（两种协议交替演示时只保留当前模式一批）
        old_ids = [r["id"] for r in conn.execute(
            "SELECT id FROM loan_requests WHERE batch_code LIKE 'LB-SCALE-%'").fetchall()]
        if old_ids:
            ph = ",".join("?" * len(old_ids))
            conn.execute(f"DELETE FROM person_loan_work WHERE loan_id IN ({ph})", old_ids)
            conn.execute(f"DELETE FROM loan_tasks WHERE loan_id IN ({ph}) AND code LIKE 'LT-SCALE-%'", old_ids)
            conn.execute(f"DELETE FROM loan_access_tokens WHERE loan_id IN ({ph})", old_ids)
            conn.execute(f"DELETE FROM local_persons WHERE loan_id IN ({ph})", old_ids)
            conn.execute(f"DELETE FROM loan_approvals WHERE loan_id IN ({ph})", old_ids)
            conn.execute(f"DELETE FROM audit_events WHERE request_id IN ({ph})", old_ids)
            conn.execute(f"DELETE FROM loan_requests WHERE id IN ({ph})", old_ids)
        # 清理同模式残留的规模任务（按编码前缀，防止 loan_id 已空）
        conn.execute("DELETE FROM loan_tasks WHERE code LIKE 'LT-SCALE-%'")

        fp = loan_fp(SCALE_HS, SCALE_HE, "post2-cash", SCALE_RS, SCALE_RE)
        mode_tag = mode[0].upper()  # L=local_profile / T=token_exchange，实体 id 与剧本常量一致
        loan_summaries = []
        for i in range(1, BATCH_SIZE + 1):
            pid = f"emp-batch-{i:02d}"
            no = f"L{i:03d}"
            name = f"借调员{i:02d}"
            lid = f"ln-scale-{mode_tag}-{i:03d}"
            arrived = i <= BATCH_ARRIVED
            conn.execute(
                "INSERT INTO loan_requests(id,code,batch_code,natural_person_id,home_store_id,recv_store_id,"
                "orig_shift_id,recv_post_id,access_mode,want_recv_start_min,want_recv_end_min,"
                "home_release_start_min,home_release_end_min,recv_start_min,recv_end_min,recv_owner_id,"
                "travel_min_each,travel_note,qual_verified_min,qual_expires_min,source_revoked,"
                "arrived_recv_min,status,created_clock_min,effective_clock_min,operation_id) "
                "VALUES(?,?,?,?,'store-1','store-2',?,'post2-cash',?,?,?,?,?,?,?,'emp-rlead',20,?,?,?,0,?,"
                "'effective',?,?,?)",
                (lid, f"LB-{mode[0].upper()}-{i:03d}", batch_code, pid, f"sh-batch-{i:02d}", mode,
                 SCALE_RS, SCALE_RE, SCALE_HS, SCALE_HE, SCALE_RS, SCALE_RE,
                 f"邻店与社区店固定相距 {TRAVEL_MIN_EACH} 分钟/程",
                 SCALE_T0, SCALE_T0 + QUAL_FRESH_MIN,
                 SCALE_T0 if arrived else None,
                 SCALE_T0 - 30, SCALE_T0, new_id("op-")))
            for party, decision, actor in (
                    ("home_supervisor", "approved", "emp-zhou"),
                    ("recv_supervisor", "confirmed", "emp-rzhou"),
                    ("employee", "confirmed", pid)):
                conn.execute(
                    "INSERT INTO loan_approvals(id,loan_id,party,decision,actor_id,decided_clock_min,"
                    "fingerprint,scope_json,note,created_clock_min) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (new_id("la-"), lid, party, decision, actor, SCALE_T0, fp,
                     json.dumps({"scale": True, "index": i}, ensure_ascii=False),
                     "规模剧本三方齐备", SCALE_T0 - 30))
            if mode == "local_profile":
                conn.execute(
                    "INSERT INTO local_persons(id,loan_id,natural_person_id,natural_person_no,public_name,"
                    "store_id,post_id,start_min,end_min,copied_qual_json,status,created_clock_min) "
                    "VALUES(?,?,?,?,?,'store-2','post2-cash',?,?,?,'active',?)",
                    (f"lp-scale-{mode_tag}-{i:03d}", lid, pid, no, name,
                     SCALE_RS, SCALE_RE,
                     json.dumps({"post_id": "post2-cash", "restricted": True,
                                  "qual_valid_to": None, "copied_at_min": SCALE_T0}, ensure_ascii=False),
                     SCALE_T0))
            if arrived:
                tid = f"lt-scale-{mode_tag}-{i:03d}"
                conn.execute(
                    "INSERT INTO loan_tasks(id,code,store_id,post_id,title,start_min,end_min,owner_id,"
                    "loan_id,status,created_clock_min) VALUES(?,?, 'store-2','post2-cash',?,?,?, 'emp-rlead',?, 'open',?)",
                    (tid, f"LT-SCALE-{mode_tag}-{i:03d}",
                     f"邻店午间收银支援·{name}", SCALE_RS, SCALE_RE, lid, SCALE_T0))
            loan_summaries.append({"loan_id": lid, "code": f"LB-{mode_tag}-{i:03d}",
                                   "person_id": pid, "person_no": no, "person_name": name,
                                   "arrived": arrived,
                                   "task_id": f"lt-scale-{mode_tag}-{i:03d}" if arrived else None,
                                   "task_code": f"LT-SCALE-{mode_tag}-{i:03d}" if arrived else None,
                                   "profile_id": f"lp-scale-{mode_tag}-{i:03d}" if mode == "local_profile" else None})
        services.add_event(
            conn, type_="loan.scale_built", actor={"id": "emp-lin", "name": "林知夏"}, clock_min=SCALE_T0,
            message=f"跨店借调规模剧本（{ACCESS_MODE_LABEL[mode]}）：获批 {BATCH_SIZE} 人、实际到店 {BATCH_ARRIVED} 人；"
                    f"预建档案 {BATCH_SIZE if mode == 'local_profile' else 0} 份，待交换 0 次",
            payload={"mode": mode, "approved": BATCH_SIZE, "arrived": BATCH_ARRIVED,
                     "profiles_created": BATCH_SIZE if mode == "local_profile" else 0})
        conn.commit()
        return scale_stats(conn, mode)
    except Exception:
        conn.rollback()
        raise


def scale_stats(conn: sqlite3.Connection, mode: str | None = None) -> dict[str, Any]:
    """当前规模批次的可观测计数：获批/到店/档案份数/交换次数/任务状态与断连状态。"""
    row = conn.execute(
        "SELECT batch_code, access_mode, COUNT(*) c FROM loan_requests "
        "WHERE batch_code LIKE 'LB-SCALE-%' GROUP BY batch_code, access_mode "
        "ORDER BY rowid DESC LIMIT 1").fetchone()
    if not row:
        return {"present": False, "mode": mode, "approved": 0, "arrived": 0,
                "profiles_created": 0, "exchange_count": 0, "tasks": {"open": 0, "claimed": 0,
                "running": 0, "done": 0, "stopped": 0}, "link": get_link(conn), "t0_min": SCALE_T0,
                "qual_expires_min": SCALE_T0 + QUAL_FRESH_MIN}
    batch = row["batch_code"]; m = row["access_mode"]
    ids = [r["id"] for r in conn.execute("SELECT id FROM loan_requests WHERE batch_code=?", (batch,)).fetchall()]
    ph = ",".join("?" * len(ids))
    arrived = conn.execute(
        f"SELECT COUNT(*) c FROM loan_requests WHERE batch_code=? AND arrived_recv_min IS NOT NULL",
        (batch,)).fetchone()["c"]
    profiles = conn.execute((f"SELECT COUNT(*) c FROM local_persons WHERE loan_id IN ({ph})"), ids).fetchone()["c"] if ids else 0
    exchanges = conn.execute(
        (f"SELECT COUNT(*) c FROM loan_access_tokens WHERE loan_id IN ({ph})"), ids).fetchone()["c"] if ids else 0
    task_counts = {r["status"]: r["c"] for r in conn.execute(
        f"SELECT status, COUNT(*) c FROM loan_tasks WHERE loan_id IN ({ph}) GROUP BY status", ids).fetchall()}
    people = []
    for r in conn.execute(
            "SELECT l.id,l.code,l.natural_person_id,e.employee_no,e.name,l.arrived_recv_min "
            "FROM loan_requests l JOIN employees e ON e.id=l.natural_person_id "
            "WHERE l.batch_code=? ORDER BY l.code", (batch,)).fetchall():
        t = conn.execute("SELECT id,code,status FROM loan_tasks WHERE loan_id=?", (r["id"],)).fetchone()
        tok = conn.execute("SELECT COUNT(*) c FROM loan_access_tokens WHERE loan_id=?", (r["id"],)).fetchone()["c"]
        lp = conn.execute("SELECT id,status FROM local_persons WHERE loan_id=?", (r["id"],)).fetchone()
        people.append({"loan_id": r["id"], "code": r["code"], "person_id": r["natural_person_id"],
                       "person_no": r["employee_no"], "person_name": r["name"],
                       "arrived": r["arrived_recv_min"] is not None,
                       "task": dict(t) if t else None, "exchange_count": tok,
                       "profile": dict(lp) if lp else None})
    return {"present": True, "batch_code": batch, "mode": m,
            "mode_label": ACCESS_MODE_LABEL[m], "approved": int(row["c"]), "arrived": int(arrived),
            "profiles_created": int(profiles), "exchange_count": int(exchanges),
            "tasks": {"open": task_counts.get("open", 0), "claimed": task_counts.get("claimed", 0),
                      "running": task_counts.get("running", 0), "done": task_counts.get("done", 0),
                      "stopped": task_counts.get("stopped", 0)},
            "link": get_link(conn), "now_min": services.get_now(conn),
            "t0_min": SCALE_T0, "qual_fresh_min": QUAL_FRESH_MIN,
            "qual_expires_min": SCALE_T0 + QUAL_FRESH_MIN, "people": people}
