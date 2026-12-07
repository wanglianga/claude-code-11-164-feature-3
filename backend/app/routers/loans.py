"""跨店借调路由：三方审批、员工行程、原店连接模拟、返岗确认、接收店模拟任务与两种接入协议。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Query

from .. import loans
from ..deps import current_employee, get_conn
from ..schemas import (
    HomeApproveIn, HomeReturnConfirmIn, LoanCancelIn, LoanCreateIn, LoanEmployeeConfirmIn,
    LoanScaleIn, LoanTaskAccessIn, LoanTaskCreateIn, LoanTaskStopIn, LoanTerminateIn,
    RecvConfirmIn, SourceLinkIn,
)

router = APIRouter(prefix="/api/loans", tags=["loans"])
task_router = APIRouter(prefix="/api/loan-tasks", tags=["loan-tasks"])
scale_router = APIRouter(prefix="/api/loan-scale", tags=["loan-scale"])


# ------------------------------------------------------------ 借调案

@router.get("")
def list_loans(status: str | None = None, mode: str | None = None,
               conn=Depends(get_conn), emp=Depends(current_employee)):
    return {"loans": loans.list_loans(conn, status=status, mode=mode)}


@router.get("/source-link")
def get_source_link(conn=Depends(get_conn), emp=Depends(current_employee)):
    return {"link": loans.get_link(conn), "now_min": loans.services.get_now(conn)}


@router.post("/source-link")
def set_source_link(body: SourceLinkIn, conn=Depends(get_conn), emp=Depends(current_employee)):
    # 连接模拟开关：排班员/双方主管均可操作（演练用）
    if emp["role"] not in ("scheduler", "supervisor"):
        from ..deps import error
        raise error(403, "FORBIDDEN_ROLE", "只有排班员/主管可以切换原店身份端连接")
    link = loans.set_link(conn, emp, body.status, body.planned_recover_min, body.note)
    conn.commit()
    return {"link": link, "now_min": loans.services.get_now(conn)}


@router.get("/scale-stats")
def scale_stats(mode: str | None = None, conn=Depends(get_conn), emp=Depends(current_employee)):
    return loans.scale_stats(conn, mode)


@router.post("", status_code=201)
def create_loan(body: LoanCreateIn, conn=Depends(get_conn), emp=Depends(current_employee)):
    return loans.create_loan(conn, emp, body.model_dump())


@router.get("/{loan_id}")
def get_loan(loan_id: str, conn=Depends(get_conn), emp=Depends(current_employee)):
    row = conn.execute("SELECT * FROM loan_requests WHERE id=?", (loan_id,)).fetchone()
    if not row:
        from ..deps import error
        raise error(404, "LOAN_NOT_FOUND", "借调案不存在")
    return loans.loan_detail(conn, row)


@router.post("/{loan_id}/employee-confirm")
def employee_confirm(loan_id: str, body: LoanEmployeeConfirmIn,
                    conn=Depends(get_conn), emp=Depends(current_employee)):
    return loans.employee_confirm_loan(conn, emp, loan_id, body.note)


@router.post("/{loan_id}/home-approve")
def home_approve(loan_id: str, body: HomeApproveIn,
                 conn=Depends(get_conn), emp=Depends(current_employee)):
    return loans.home_approve_loan(conn, emp, loan_id, body.model_dump(exclude_unset=True))


@router.post("/{loan_id}/home-reject")
def home_reject(loan_id: str, body: LoanCancelIn,
                conn=Depends(get_conn), emp=Depends(current_employee)):
    return loans.reject_loan(conn, emp, loan_id, "home", body.reason or body.note)


@router.post("/{loan_id}/recv-confirm")
def recv_confirm(loan_id: str, body: RecvConfirmIn,
                  conn=Depends(get_conn), emp=Depends(current_employee)):
    return loans.recv_confirm_loan(conn, emp, loan_id, body.model_dump(exclude_unset=True))


@router.post("/{loan_id}/recv-reject")
def recv_reject(loan_id: str, body: LoanCancelIn,
                 conn=Depends(get_conn), emp=Depends(current_employee)):
    return loans.reject_loan(conn, emp, loan_id, "recv", body.reason or body.note)


@router.post("/{loan_id}/cancel")
def cancel_loan(loan_id: str, body: LoanCancelIn,
                conn=Depends(get_conn), emp=Depends(current_employee)):
    return loans.cancel_loan(conn, emp, loan_id, body.reason)


@router.post("/{loan_id}/arrive")
def arrive(loan_id: str, body: LoanEmployeeConfirmIn,
           conn=Depends(get_conn), emp=Depends(current_employee)):
    return loans.arrive_loan(conn, emp, loan_id, body.note)


@router.post("/{loan_id}/escalate")
def escalate(loan_id: str, body: LoanCancelIn,
             conn=Depends(get_conn), emp=Depends(current_employee)):
    return loans.escalate_loan(conn, emp, loan_id, body.reason or body.note)


@router.post("/{loan_id}/terminate")
def terminate(loan_id: str, body: LoanTerminateIn,
               conn=Depends(get_conn), emp=Depends(current_employee)):
    return loans.terminate_loan(conn, emp, loan_id, body.reason)


@router.post("/{loan_id}/source-revoke")
def source_revoke(loan_id: str, body: LoanCancelIn,
                   conn=Depends(get_conn), emp=Depends(current_employee)):
    if emp["role"] not in ("scheduler", "supervisor"):
        from ..deps import error
        raise error(403, "FORBIDDEN_ROLE", "只有排班员/原店主管可以模拟源资格撤销")
    return loans.revoke_source_qualification(conn, emp, loan_id, body.reason)


@router.post("/{loan_id}/return-home")
def return_home(loan_id: str, body: LoanEmployeeConfirmIn,
                conn=Depends(get_conn), emp=Depends(current_employee)):
    return loans.return_home(conn, emp, loan_id, body.note)


@router.post("/{loan_id}/home-return-confirm")
def home_return_confirm(loan_id: str, body: HomeReturnConfirmIn,
                        conn=Depends(get_conn), emp=Depends(current_employee)):
    return loans.home_return_confirm(conn, emp, loan_id, body.model_dump())


# ------------------------------------------------------------ 接收店本地任务系统

@task_router.get("")
def list_tasks(store_id: str | None = Query(default=None),
               conn=Depends(get_conn), emp=Depends(current_employee)):
    return loans.list_tasks(conn, store_id)


@task_router.post("", status_code=201)
def create_task(body: LoanTaskCreateIn, conn=Depends(get_conn), emp=Depends(current_employee)):
    return loans.create_task(conn, emp, body.model_dump())


@task_router.post("/{task_id}/exchange")
def exchange(task_id: str, body: LoanTaskAccessIn,
             conn=Depends(get_conn), emp=Depends(current_employee)):
    return loans.exchange_token(conn, emp, task_id, body.model_dump())


@task_router.post("/{task_id}/claim")
def claim(task_id: str, body: LoanTaskAccessIn,
          x_loan_token: str | None = Header(default=None),
          conn=Depends(get_conn), emp=Depends(current_employee)):
    return loans.claim_task(conn, emp, task_id, body.model_dump(), x_loan_token)


@task_router.post("/{task_id}/start")
def start(task_id: str, body: LoanTaskAccessIn,
          conn=Depends(get_conn), emp=Depends(current_employee)):
    return loans.start_task(conn, emp, task_id, body.model_dump())


@task_router.post("/{task_id}/complete")
def complete(task_id: str, body: LoanTaskAccessIn,
             conn=Depends(get_conn), emp=Depends(current_employee)):
    return loans.complete_task(conn, emp, task_id, body.model_dump())


@task_router.post("/{task_id}/stop")
def stop(task_id: str, body: LoanTaskStopIn,
         conn=Depends(get_conn), emp=Depends(current_employee)):
    return loans.stop_task(conn, emp, task_id, body.reason)


# ------------------------------------------------------------ 规模剧本

@scale_router.post("/scenario")
def scale_scenario(body: LoanScaleIn, conn=Depends(get_conn), emp=Depends(current_employee)):
    if emp["role"] not in ("scheduler", "supervisor"):
        from ..deps import error
        raise error(403, "FORBIDDEN_ROLE", "只有排班员/主管可以加载借调规模剧本")
    return loans.build_scale_scenario(conn, body.mode)


@scale_router.get("/stats")
def scale_stats2(mode: str | None = None, conn=Depends(get_conn), emp=Depends(current_employee)):
    return loans.scale_stats(conn, mode)
